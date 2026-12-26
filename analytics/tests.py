"""Filtros de Reportes (zona, responsable y su conexión) e historial con aceite y trampas."""
import csv
import io
from datetime import datetime, time, timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from inventory.models import Rack, Tienda, Zona
from operations.models import RegistroActividad, TipoActividad
from planning.models import EstadoOrden, OrdenPreventiva
from servicios.models import EmpresaContratista, OrdenServicio, TipoServicio, TrampaGrasa
from users.models import Rol, Tecnico


class Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        def usuario(username, rol, nombre, **extra):
            return Tecnico.objects.create(username=username, first_name=nombre, rol=rol, **extra)

        cls.norte = Zona.objects.create(nombre='Norte')
        cls.sur = Zona.objects.create(nombre='Sur')
        cls.apagada = Zona.objects.create(nombre='Zona Apagada', activo=False)
        cls.t_norte = Tienda.objects.create(codigo='N1', nombre='Tienda Norte Uno', zona=cls.norte)
        cls.t_norte2 = Tienda.objects.create(codigo='N2', nombre='Tienda Norte Dos', zona=cls.norte)
        cls.t_sur = Tienda.objects.create(codigo='S1', nombre='Tienda Sur Uno', zona=cls.sur)
        cls.racks = {t: Rack.objects.create(id_qr=f'RACK-{t.codigo}', tienda=t, compresores_media=1)
                     for t in (cls.t_norte, cls.t_norte2, cls.t_sur)}

        cls.jefe = usuario('jefe', Rol.JEFE, 'Jefa')
        cls.coordinador = usuario('coord', Rol.COORDINADOR, 'Coordina')
        cls.coordinador.zonas.add(cls.norte)
        cls.planeacion = usuario('plan', Rol.PLANEACION, 'Planea')
        cls.ana = usuario('ana', Rol.TECNICO, 'Ana')
        cls.beto = usuario('beto', Rol.TECNICO, 'Beto')
        cls.sinnada = usuario('sinnada', Rol.TECNICO, 'Sinnada')
        cls.empresa = EmpresaContratista.objects.create(nombre='Frío Ficticio')
        cls.externa = EmpresaContratista.objects.create(nombre='Externa Inventada', reporta_en_sigma=False)
        cls.vacia = EmpresaContratista.objects.create(nombre='Sin Trabajos')
        cls.contratista = usuario('contra', Rol.CONTRATISTA, 'Carla', empresa=cls.empresa)

        cls.hoy = timezone.localdate()
        cls.ahora = timezone.make_aware(datetime.combine(cls.hoy, time(10)))
        cls.v_ana = cls.visita(cls.t_norte, cls.ana, cls.ahora - timedelta(days=1), minutos=30)
        cls.v_beto = cls.visita(cls.t_sur, cls.beto, cls.ahora - timedelta(days=20), minutos=50)
        # Aceite en curso/terminado por una empresa en SIGMA y trampas marcadas por una externa.
        cls.interna = cls.servicio(cls.t_norte, TipoServicio.ACEITE, empresa=cls.empresa,
                                   estado=EstadoOrden.COMPLETADA, iniciada_en=cls.ahora - timedelta(days=2),
                                   completada_en=cls.ahora - timedelta(days=2) + timedelta(minutes=90))
        cls.hecha = cls.servicio(cls.t_sur, TipoServicio.TRAMPAS, empresa=cls.externa,
                                 estado=EstadoOrden.COMPLETADA, completada_en=cls.ahora,
                                 fecha_realizada=cls.hoy - timedelta(days=3))

    @classmethod
    def visita(cls, tienda, tecnico, inicio, minutos):
        return RegistroActividad.objects.create(
            rack=cls.racks[tienda], tecnico=tecnico, tipo_actividad=TipoActividad.PREVENTIVO,
            hora_inicio=inicio, hora_fin=inicio + timedelta(minutes=minutos), cerrado=True)

    @classmethod
    def servicio(cls, tienda, tipo, **campos):
        return OrdenServicio.objects.create(tienda=tienda, tipo=tipo, fecha_programada=cls.hoy, **campos)

    def ver(self, usuario=None, nombre='analytics:dashboard', **params):
        self.client.force_login(usuario or self.jefe)
        return self.client.get(reverse(nombre), params)

    def csv(self, usuario=None, nombre='analytics:exportar', **params):
        r = self.ver(usuario, nombre, **params)
        texto = b''.join(r.streaming_content).decode('utf-8-sig')
        return list(csv.reader(io.StringIO(texto)))

    def opciones(self, usuario=None, **params):
        datos = self.ver(usuario, 'analytics:opciones', **params).json()
        return {clave: [o['nombre'] for o in lista] for clave, lista in datos.items()}


class HistorialServiciosTest(Base):

    def test_tabla_intercalada_y_enlaces(self):
        r = self.ver()
        self.assertEqual([(type(f).__name__, f.pk) for f in r.context['historial']], [
            ('RegistroActividad', self.v_ana.pk), ('OrdenServicio', self.interna.pk),
            ('OrdenServicio', self.hecha.pk), ('RegistroActividad', self.v_beto.pk)])
        self.assertEqual(r.context['visitas_conteo'], 4)
        self.assertContains(r, '<th>Responsable</th>')
        self.assertContains(r, reverse('servicios:pdf', args=[self.interna.pk]))
        self.assertContains(r, reverse('servicios:orden', args=[self.hecha.pk]))
        self.assertNotContains(r, reverse('servicios:pdf', args=[self.hecha.pk]))
        # MTTR: 30, 50 y 90 minutos; la externa no cuenta.
        self.assertEqual(r.context['mttr_minutos'], 56.7)

    def test_csv(self):
        filas = self.csv()
        self.assertEqual(filas[0][1], 'Responsable')
        self.assertEqual(filas[0][3:5], ['Tienda', 'Zona'])
        # La zona sale en todos los tipos de fila (visita y servicios).
        self.assertEqual({(f[3], f[4]) for f in filas[1:]}, {('Tienda Norte Uno', 'Norte'), ('Tienda Sur Uno', 'Sur')})
        fecha = self.hoy - timedelta(days=3)
        self.assertIn([f'{fecha:%d/%m/%Y}', 'Externa Inventada', '0 equipos', 'Tienda Sur Uno', 'Sur', 'Trampas de grasa',
                       'Mantenimiento', 'Cerrado', '—'], filas)
        interna = next(f for f in filas if f[5] == 'Cambio de aceite')
        self.assertEqual((interna[1], interna[6], interna[8]), ('Frío Ficticio', 'Cambio de aceite', '90'))

    def test_externa_usa_la_fecha_de_realizacion(self):
        dia = self.hoy - timedelta(days=3)
        r = self.ver(fecha_inicio=dia, fecha_fin=dia)
        self.assertEqual([f.pk for f in r.context['historial']], [self.hecha.pk])
        self.assertIsNone(r.context['mttr_minutos'])

    def test_solo_trabajo_real(self):
        for extra in ({'estado': EstadoOrden.PROGRAMADA, 'iniciada_en': self.ahora},
                      {'estado': EstadoOrden.CANCELADA, 'iniciada_en': self.ahora},
                      {'estado': EstadoOrden.PROGRAMADA},
                      {'estado': EstadoOrden.COMPLETADA, 'iniciada_en': self.ahora, 'reemplazada': True}):
            self.servicio(self.t_norte, TipoServicio.ACEITE, tecnico=self.sinnada, **extra)
        self.assertEqual(self.ver().context['visitas_conteo'], 4)
        self.assertNotIn('Sinnada', self.opciones()['tecnicos'])

    def test_en_ejecucion_aparece(self):
        orden = self.servicio(self.t_norte, TipoServicio.ACEITE, tecnico=self.sinnada,
                              estado=EstadoOrden.EN_EJECUCION, iniciada_en=self.ahora)
        r = self.ver(responsable=f't:{self.sinnada.pk}')
        self.assertEqual([(f.pk, f.cerrado, f.duracion) for f in r.context['historial']], [(orden.pk, False, None)])

    def test_tipo_de_equipo(self):
        for tipo, pk, titulo in (('aceite', self.interna.pk, 'Cambio de aceite'),
                                 ('trampas', self.hecha.pk, 'Trampas de grasa')):
            r = self.ver(tipo_activo=tipo)
            self.assertEqual([f.pk for f in r.context['historial']], [pk])
            self.assertEqual(r.context['titulo_contador'], f'Visitas totales ({titulo})')
        r = self.ver(tipo_activo='racks')
        self.assertEqual(r.context['visitas_conteo'], 2)

    def test_consultas_constantes(self):
        def consultas():
            self.client.force_login(self.jefe)
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(reverse('analytics:dashboard'))
            with CaptureQueriesContext(connection) as exportar:
                b''.join(self.client.get(reverse('analytics:exportar')).streaming_content)
            return len(ctx), len(exportar)

        antes = consultas()
        trampa = TrampaGrasa.objects.create(id_qr='TG-1', tienda=self.t_norte, ubicacion='Cocina')
        for n in range(4):
            orden = self.servicio(self.t_norte, TipoServicio.TRAMPAS, empresa=self.externa,
                                  estado=EstadoOrden.COMPLETADA, completada_en=self.ahora, fecha_realizada=self.hoy)
            orden.items.create(trampa=trampa, hecho=True)
            self.servicio(self.t_sur, TipoServicio.ACEITE, tecnico=self.ana, estado=EstadoOrden.COMPLETADA,
                          iniciada_en=self.ahora, completada_en=self.ahora)
        self.assertEqual(consultas(), antes)


class FiltrosTest(Base):

    def test_zona_limita_tiendas_y_datos(self):
        r = self.ver(zona=self.norte.pk)
        self.assertEqual([t.pk for t in r.context['tiendas']], [self.t_norte2.pk, self.t_norte.pk])
        self.assertEqual(r.context['visitas_conteo'], 2)
        self.assertNotIn(self.apagada, r.context['zonas'])
        self.assertEqual(self.opciones(zona=self.sur.pk)['tiendas'], ['Tienda Sur Uno'])
        self.assertEqual(len(self.opciones()['tiendas']), 3)

    def test_tienda_de_otra_zona_se_ignora(self):
        r = self.ver(zona=self.norte.pk, tienda=self.t_sur.pk)
        self.assertEqual((r.context['tienda_seleccionada'], r.context['visitas_conteo']), ('', 2))
        self.assertEqual(len(self.csv(zona=self.norte.pk, tienda=self.t_sur.pk)), 3)

    def test_responsables_solo_con_datos(self):
        self.assertEqual(self.opciones()['tecnicos'], ['Ana', 'Beto'])
        # La empresa sin usuarios aparece porque tiene trabajos; la vacía no.
        self.assertFalse(self.externa.usuarios.exists())
        self.assertEqual(self.opciones()['contratistas'], ['Externa Inventada', 'Frío Ficticio'])

    def test_responsables_segun_cada_filtro(self):
        casos = (
            ({'zona': self.norte.pk}, ['Ana'], ['Frío Ficticio']),
            ({'tienda': self.t_sur.pk}, ['Beto'], ['Externa Inventada']),
            ({'tipo_activo': 'racks'}, ['Ana', 'Beto'], []),
            ({'tipo_activo': 'trampas'}, [], ['Externa Inventada']),
            ({'tipo_activo': 'plantas'}, [], []),
            ({'fecha_inicio': self.hoy - timedelta(days=2)}, ['Ana'], ['Frío Ficticio']),
            ({'fecha_fin': self.hoy - timedelta(days=4)}, ['Beto'], []),
        )
        for params, tecnicos, contratistas in casos:
            datos = self.opciones(**params)
            self.assertEqual((datos['tecnicos'], datos['contratistas']), (tecnicos, contratistas), params)

    def test_opciones_miran_todo_el_historial_no_solo_cien_filas(self):
        for n in range(100):
            self.visita(self.t_norte, self.ana, self.ahora - timedelta(minutes=n), minutos=1)
        self.assertIn('Beto', self.opciones()['tecnicos'])

    def test_filtrar_por_responsable(self):
        r = self.ver(responsable=f'e:{self.externa.pk}')
        self.assertEqual([f.pk for f in r.context['historial']], [self.hecha.pk])
        self.assertEqual(r.context['visitas_conteo'], 1)
        self.assertEqual(r.context['responsable_seleccionado'], f'e:{self.externa.pk}')
        self.assertContains(r, f'<option value="e:{self.externa.pk}" selected>')
        self.assertContains(r, f'responsable=e%3A{self.externa.pk}', count=2)
        r = self.ver(responsable=f't:{self.ana.pk}')
        self.assertEqual([f.pk for f in r.context['historial']], [self.v_ana.pk])

    def test_responsable_sin_datos_se_ignora_igual_en_pantalla_y_csv(self):
        params = {'zona': self.norte.pk, 'responsable': f't:{self.beto.pk}'}
        r = self.ver(**params)
        self.assertEqual((r.context['responsable_seleccionado'], r.context['visitas_conteo']), ('', 2))
        self.assertEqual(self.csv(**params), self.csv(zona=self.norte.pk))

    def test_cobertura_y_resumen_de_servicios(self):
        for tecnico, tienda in ((self.ana, self.t_norte), (self.beto, self.t_sur)):
            OrdenPreventiva.objects.create(rack=self.racks[tienda], tienda=tienda, tecnico=tecnico,
                                           fecha_original=self.hoy, fecha_programada=self.hoy)

        def cifras(**params):
            r = self.ver(fecha_inicio=self.hoy - timedelta(days=30), fecha_fin=self.hoy, **params)
            return (r.context['cobertura_global']['racks']['programados'],
                    sum(s['programados'] for s in r.context['servicios']))

        self.assertEqual(cifras(), (2, 2))
        self.assertEqual(cifras(zona=self.sur.pk), (1, 1))
        self.assertEqual(cifras(responsable=f't:{self.ana.pk}'), (1, 0))
        self.assertEqual(cifras(responsable=f'e:{self.empresa.pk}'), (0, 1))

    def test_csv_de_servicios(self):
        trampa = TrampaGrasa.objects.create(id_qr='TG-1', tienda=self.t_sur, ubicacion='Cocina')
        self.hecha.items.create(trampa=trampa, hecho=True)
        rack = self.interna.items.create(rack=self.racks[self.t_norte], hecho=True)
        for params, tickets in (({}, {self.hecha.ticket, self.interna.ticket}),
                                ({'zona': self.sur.pk}, {self.hecha.ticket}),
                                ({'responsable': f'e:{self.empresa.pk}'}, {rack.orden.ticket})):
            filas = self.csv(nombre='servicios:exportar', **params)
            self.assertEqual({f[0] for f in filas[1:]}, tickets, params)

    def test_coordinador_no_ve_lo_ajeno_ni_forzando(self):
        trampa = TrampaGrasa.objects.create(id_qr='TG-1', tienda=self.t_sur, ubicacion='Cocina')
        self.hecha.items.create(trampa=trampa, hecho=True)
        for params in ({}, {'zona': self.sur.pk}, {'tienda': self.t_sur.pk},
                       {'responsable': f't:{self.beto.pk}'}, {'responsable': f'e:{self.externa.pk}'}):
            r = self.ver(self.coordinador, **params)
            self.assertEqual([z.pk for z in r.context['zonas']], [self.norte.pk])
            for ajeno in ('Tienda Sur Uno', 'Beto', 'Externa Inventada'):
                self.assertNotContains(r, ajeno)
            datos = self.opciones(self.coordinador, **params)
            self.assertEqual((datos['tecnicos'], datos['contratistas']), (['Ana'], ['Frío Ficticio']), params)
            self.assertNotIn('Tienda Sur Uno', datos['tiendas'])
            self.assertNotIn('Sur Uno', str(self.csv(self.coordinador, **params)))
            self.assertNotIn('Sur Uno', str(self.csv(self.coordinador, 'servicios:exportar', **params)))

    def test_opciones_solo_gestion(self):
        for usuario in (self.ana, self.contratista, self.planeacion):
            r = self.ver(usuario, 'analytics:opciones')
            self.assertEqual(r.status_code, 302, usuario.rol)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('analytics:opciones')).status_code, 302)

    def test_parametros_basura(self):
        basura = ('x', 'e:abc', 't:', 'z:1', '999', '-1', '²', 't:²', '9' * 30, 'e:' + '9' * 30, '9999-12-31',
                  '0001-01-01')
        for valor in basura:
            params = dict.fromkeys(('zona', 'tienda', 'responsable', 'tipo_activo', 'fecha_inicio', 'fecha_fin'), valor)
            for nombre in ('analytics:dashboard', 'analytics:opciones'):
                self.assertEqual(self.ver(nombre=nombre, **params).status_code, 200, (nombre, valor))
            self.csv(**params)
            self.csv(nombre='servicios:exportar', **params)
        r = self.ver(zona=999, responsable='e:abc', tienda='x')
        self.assertEqual(r.context['visitas_conteo'], 4)
