"""Preventivo de aires acondicionados: activación por zona, registro, programación por tienda,
visita única con un informe, permisos y reportes."""
import io
from datetime import timedelta
from importlib import import_module

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader

from inventory.forms import AireForm, RackForm, buscar_por_qr, describir_tipo
from inventory.models import (
    AireAcondicionado, AsignacionTecnico, Especialidad, Marca, PlantaElectrica, Rack, Tienda, Zona,
)
from operations import fotos, services as campo
from operations.models import FotoIntervencion, RevisionAire, VisitaAires
from operations.pruebas import cargar_fotos, registrar_firma
from operations.test_fotos import imagen
from planning import services
from planning.forms import OrdenPuntualForm, ProgramacionMasivaForm
from planning.models import (
    EstadoOrden, EventoProgramacion, Frecuencia, OrdenPreventiva, PlanMantenimiento, PoliticaFrecuencia,
    TipoEquipo, TipoEvento, tipo_de,
)
from users.models import Rol

User = get_user_model()
HOY = timezone.localdate()
EXIGIR = override_settings(PREVENTIVO_SOLO_PROGRAMADO_DESDE=HOY - timedelta(days=1))
NO_EXIGIR = override_settings(PREVENTIVO_SOLO_PROGRAMADO_DESDE=HOY + timedelta(days=30))


def usuario(nombre, rol, *zonas):
    u = User.objects.create_user(username=nombre, password=None, rol=rol, first_name=nombre.title())
    u.zonas.set(zonas)
    return u


@EXIGIR
class Base(TestCase):
    n_aires = 3

    @classmethod
    def setUpTestData(cls):
        PoliticaFrecuencia.objects.all().delete()
        cls.za = Zona.objects.create(nombre='Magdalena', aires_activo=True)
        cls.zb = Zona.objects.create(nombre='Sur')
        cls.ta = Tienda.objects.create(nombre='Tienda Alfa', codigo='A1', zona=cls.za)
        cls.ta2 = Tienda.objects.create(nombre='Tienda Alfa Dos', codigo='A2', zona=cls.za)
        cls.tb = Tienda.objects.create(nombre='Tienda Bravo', codigo='B1', zona=cls.zb)
        cls.coord = usuario('coordmag', Rol.COORDINADOR, cls.za)
        cls.coord_b = usuario('coordsur', Rol.COORDINADOR, cls.zb)
        cls.jefe = usuario('jefe', Rol.JEFE)
        cls.tec = usuario('tecuno', Rol.TECNICO, cls.za)
        cls.tec_b = usuario('tecsur', Rol.TECNICO, cls.zb)
        cls.aires = [cls.aire(cls.ta, i) for i in range(1, cls.n_aires + 1)]
        cls.otro = cls.aire(cls.ta2, 90)

    @staticmethod
    def aire(tienda, i, **extra):
        return AireAcondicionado.objects.create(
            tienda=tienda, id_qr=f'AIRE-{tienda.codigo}-{i:02d}', tipo='mini_split', ubicacion=f'Oficina {i:02d}', **extra)

    def programar(self, aires=None, fecha=None, tecnico=None):
        return services.programacion_masiva(self.coord, aires or self.aires, Frecuencia.MENSUAL, fecha or HOY,
                                            tecnico=tecnico or self.tec, fecha_fija=True)

    def iniciar(self, tienda=None, tecnico=None):
        return campo.iniciar_visita_aires(tecnico or self.tec, tienda or self.ta)

    def datos(self, visita, **por_revision):
        """POST de la visita: por defecto todos revisados con un amperaje."""
        datos = {}
        for r in visita.revisiones.all():
            valores = por_revision.get(f'r{r.aire_id}', {'estado': 'si', 'amperaje': '4,5'})
            datos.update({f'a{r.pk}-{k}': v for k, v in valores.items()})
        return datos

    def enviar(self, visita, accion='finalizar', tecnico=None, extra=None, con_fotos=True, **por_revision):
        visita.refresh_from_db()
        if con_fotos and accion == 'finalizar' and not visita.cerrado:
            cargar_fotos(visita)
        self.client.force_login(tecnico or self.tec)
        return self.client.post(reverse('operations:visita_aires', args=[visita.pk]),
                                {**self.datos(visita, **por_revision), 'accion': accion, **(extra or {})})

    def ver(self, quien, nombre, *args, **params):
        self.client.force_login(quien)
        return self.client.get(reverse(nombre, args=args), params)


class ActivacionTest(Base):
    def test_zona_inactiva_bloquea_registro_programacion_y_visita(self):
        aire = AireAcondicionado.objects.create(tienda=self.ta, id_qr='X', tipo='otro', ubicacion='x')
        aire.tienda = self.tb
        aire.save()
        with self.assertRaises(ValidationError):
            AireAcondicionado(tienda=self.tb, id_qr='NUEVO', tipo='otro', ubicacion='x').full_clean()
        form = AireForm({'tienda': self.tb.pk, 'id_qr': 'N1', 'tipo': 'otro', 'ubicacion': 'x'}, usuario=self.jefe)
        self.assertFalse(form.is_valid())
        self.assertIn('tienda', form.errors)
        for accion in (lambda: services.crear_orden_puntual(aire, HOY, self.coord),
                       lambda: services.crear_plan(aire, self.coord, frecuencia='mensual', fecha_inicio=HOY),
                       lambda: self.programar([aire])):
            with self.assertRaises(ValidationError):
                accion()
        self.assertNotIn(aire, services.equipos_sin_plan())
        self.assertNotIn(f'aire:{aire.pk}', str(OrdenPuntualForm(usuario=self.jefe)['equipo']))
        with self.assertRaises(ValueError):
            self.iniciar(self.tb)
        self.assertEqual(self.ver(self.tec, 'operations:ficha_aires', self.tb.pk).status_code, 404)
        self.client.force_login(self.tec)
        self.assertEqual(self.client.post(reverse('operations:iniciar_aires', args=[self.tb.pk])).status_code, 404)

    def test_desactivar_no_borra_ni_genera_y_bloquea_reprogramar(self):
        self.programar()
        antes = OrdenPreventiva.objects.count()
        Zona.objects.filter(pk=self.za.pk).update(aires_activo=False)
        self.assertEqual(services.generar_ordenes(dias=400), 0)
        for plan in PlanMantenimiento.objects.all():
            self.assertEqual(services.replanificar(plan), 0)
        self.assertEqual(OrdenPreventiva.objects.exclude(estado=EstadoOrden.CANCELADA).count(), antes)
        orden = OrdenPreventiva.objects.first()
        with self.assertRaises(ValueError):
            services.reprogramar(orden, HOY + timedelta(days=3), 'x', self.coord)
        self.assertEqual(AireAcondicionado.objects.count(), 4)
        self.assertNotContains(self.ver(self.tec, 'planning:mi_agenda'), 'Iniciar visita')

    def test_solo_jefe_y_transversal_cambian_el_interruptor(self):
        datos = {'accion': 'aires', 'zona': self.zb.pk, 'activar': '1'}
        self.client.force_login(self.coord)
        self.assertEqual(self.client.post(reverse('inventory:zonas'), datos).status_code, 403)
        self.client.force_login(self.jefe)
        self.client.post(reverse('inventory:zonas'), datos)
        self.zb.refresh_from_db()
        self.assertTrue(self.zb.aires_activo)
        self.client.post(reverse('inventory:zonas'), {**datos, 'activar': '0'})
        self.zb.refresh_from_db()
        self.assertFalse(self.zb.aires_activo)

    def test_migracion_activa_magdalena_sin_crear_zonas(self):
        migracion = import_module('inventory.migrations.0012_aires_magdalena_y_marcas')
        Zona.objects.update(aires_activo=False)
        Zona.objects.create(nombre='ZONA MÁGDALENA centro')
        total = Zona.objects.count()
        migracion.activar_magdalena(apps, None)
        self.assertEqual(Zona.objects.count(), total)
        self.assertEqual(set(Zona.objects.filter(aires_activo=True).values_list('nombre', flat=True)),
                         {'Magdalena', 'ZONA MÁGDALENA centro'})


class RegistroTest(Base):
    def test_registra_con_solo_tipo_y_ubicacion_y_marcas_de_aires(self):
        self.assertIn('CARRIER', [m.nombre for m in Marca.para('aire')])
        self.assertIn('CARRIER', [m.nombre for m in Marca.para('rack')])
        self.assertNotIn('LG', [m.nombre for m in Marca.para('rack')])
        self.assertNotIn('LG', [m.nombre for m in Marca.para('planta')])
        self.client.force_login(self.coord)
        r = self.client.post(reverse('inventory:registrar'), {
            'tipo': 'aire', 'tienda': self.ta.pk, 'id_qr': 'sin tipo', 'ubicacion': 'Cajas'})
        self.assertEqual(r.status_code, 200)
        self.assertIn('tipo', r.context['form'].errors)
        form = AireForm({'tienda': self.ta.pk, 'id_qr': 'aire nuevo', 'tipo': 'cassette', 'ubicacion': 'Cajas',
                         'marca': 'LG', 'refigerante': 'R-410A', 'capacidad_btu': 24000, 'fases': 1}, usuario=self.coord)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().id_qr, 'AIRE NUEVO')
        self.assertContains(self.ver(self.coord, 'inventory:equipos', tipo='aire'), 'AIRE NUEVO')
        self.assertContains(self.ver(self.coord, 'inventory:registrar'), '?tipo=aire')

    def test_codigo_unico_entre_tipos(self):
        rack = Rack.objects.create(id_qr='EQ-1', tienda=self.ta, compresores_media=1)
        form = AireForm({'tienda': self.ta.pk, 'id_qr': 'eq 1', 'tipo': 'otro', 'ubicacion': 'x'}, usuario=self.coord)
        self.assertFalse(form.is_valid())
        self.assertIn('id_qr', form.errors)
        form = RackForm({'id_qr': self.aires[0].id_qr.lower()}, usuario=self.coord)
        self.assertFalse(form.is_valid())
        self.assertIn('Aire acondicionado', str(form.errors['id_qr']))
        self.assertEqual(buscar_por_qr('eq1'), rack)
        self.assertEqual(describir_tipo(self.aires[0]), 'Aire acondicionado')

    def test_coordinador_de_otra_zona_no_registra_ni_ve(self):
        self.client.force_login(self.coord_b)
        r = self.client.post(reverse('inventory:registrar'), {
            'tipo': 'aire', 'tienda': self.ta.pk, 'id_qr': 'Z9', 'tipo_aire': '', 'ubicacion': 'x'})
        self.assertIn('tienda', r.context['form'].errors)
        self.assertNotContains(self.ver(self.coord_b, 'inventory:equipos'), self.aires[0].id_qr)


class ProgramacionTest(Base):
    def test_toda_la_tienda_de_una_vez(self):
        self.client.force_login(self.coord)
        url = reverse('planning:programar_aires')
        r = self.client.get(url, {'tienda': self.ta.pk})
        self.assertContains(r, self.aires[0].id_qr)
        sabado = HOY + timedelta(days=(5 - HOY.weekday()) % 7 + 7)
        r = self.client.post(url, {'tienda': self.ta.pk, 'aires': [a.pk for a in self.aires[:2]], 'fecha': sabado,
                                   'frecuencia': 'mensual', 'tecnico': self.tec.pk, 'tolerancia_dias': 3})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(PlanMantenimiento.objects.filter(aire__isnull=False).count(), 2)  # uno desmarcado
        primeras = OrdenPreventiva.objects.filter(fecha_programada=sabado)
        self.assertEqual(primeras.count(), 2)
        self.assertEqual({o.tecnico for o in primeras}, {self.tec})
        self.assertEqual(len({o.ticket for o in primeras}), 2)
        r = self.client.get(url, {'tienda': self.ta.pk})
        self.assertEqual(list(r.context['form'].fields['aires'].queryset), [self.aires[2]])

    def test_permisos_de_zona(self):
        url = reverse('planning:programar_aires')
        self.client.force_login(self.coord_b)
        self.assertEqual(self.client.get(url, {'tienda': self.ta.pk}).status_code, 404)
        self.assertEqual(self.client.post(url, {'tienda': self.ta.pk, 'aires': [self.aires[0].pk]}).status_code, 404)
        self.assertFalse(PlanMantenimiento.objects.exists())
        for quien in (self.jefe, self.tec):
            self.client.force_login(quien)
            self.assertEqual(self.client.get(url).status_code, 302)
        form = OrdenPuntualForm({'equipo': f'aire:{self.aires[0].pk}', 'fecha': HOY, 'tecnico': self.tec.pk,
                                 'tolerancia_dias': 1}, usuario=self.coord_b)
        self.assertFalse(form.is_valid())
        self.programar()
        orden = OrdenPreventiva.objects.first()
        self.assertEqual(self.ver(self.coord_b, 'planning:orden', orden.pk).status_code, 404)
        self.assertEqual(self.ver(self.coord, 'planning:orden', orden.pk).status_code, 200)
        self.assertNotContains(self.ver(self.coord_b, 'planning:planes'), self.aires[0].id_qr)

    def test_lote_sin_consultas_por_aire(self):
        def medir(tienda, cantidad):
            aires = [self.aire(tienda, 100 + i) for i in range(cantidad)]
            with CaptureQueriesContext(connection) as ctx:
                self.programar(aires)
            return len(ctx)
        medir(self.ta, 1)  # el primer lote crea el consecutivo
        self.assertEqual(medir(self.ta2, 2), medir(Tienda.objects.create(nombre='T3', codigo='T3', zona=self.za), 8))

    def test_listados_sin_consultas_por_aire(self):
        def contar(nombre, quien):
            self.client.force_login(quien)
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(self.client.get(reverse(nombre)).status_code, 200)
            return len(ctx)
        vistas = [('planning:mi_agenda', self.tec), ('planning:calendario', self.coord),
                  ('planning:planes', self.coord), ('analytics:dashboard', self.coord)]
        self.programar(self.aires[:1])
        antes = [contar(*v) for v in vistas]
        self.programar(self.aires[1:])
        self.assertEqual([contar(*v) for v in vistas], antes)

    def test_frecuencia_propia_del_jefe(self):
        rack = Rack.objects.create(id_qr='R1', tienda=self.ta, compresores_media=1)
        services.definir_frecuencia('aire', Frecuencia.TRIMESTRAL, self.jefe)
        with self.assertRaises(ValidationError):
            services.crear_plan(self.aires[0], self.coord, frecuencia='mensual', fecha_inicio=HOY)
        services.crear_plan(rack, self.coord, frecuencia='mensual', fecha_inicio=HOY)
        plan, _ = services.crear_plan(self.aires[0], self.coord, frecuencia='trimestral', fecha_inicio=HOY)
        self.assertEqual(plan.especialidad, Especialidad.AIRES)
        self.assertEqual(tipo_de(plan), TipoEquipo.AIRE)
        self.assertEqual(services.definir_frecuencia('aire', 'semestral', self.jefe, ajustar_planes=True), 1)
        self.assertEqual(PlanMantenimiento.objects.get(rack=rack).frecuencia, 'mensual')
        self.client.force_login(self.jefe)
        self.assertContains(self.client.get(reverse('planning:frecuencias')), 'Aires acondicionados')

    def test_masiva_y_tecnico_asignado_a_la_tienda(self):
        with self.assertRaises(ValidationError):
            services.programacion_masiva(self.coord, self.aires, 'mensual', HOY)
        for a in (self.tec, self.tec_b):
            AsignacionTecnico.objects.create(
                tecnico=a, tienda=self.ta,
                especialidad=Especialidad.AIRES if a == self.tec_b else Especialidad.RACKS)
        services.programacion_masiva(self.coord, self.aires, 'mensual', HOY)
        self.assertEqual({p.tecnico for p in PlanMantenimiento.objects.all()}, {self.tec_b})
        form = ProgramacionMasivaForm(usuario=self.coord)
        self.assertIn('aires', dict(form.fields['tipo'].choices))
        self.assertEqual(services.equipos_sin_plan(tipo='aires'), [self.otro])

    def test_agenda_agrupa_por_tienda_y_fecha(self):
        self.programar()
        r = self.ver(self.tec, 'planning:mi_agenda')
        self.assertContains(r, '3 aires · Tienda Alfa')
        self.assertContains(r, 'Iniciar visita', count=r.content.decode().count('3 aires · Tienda Alfa'))
        self.assertContains(r, reverse('operations:ficha_aires', args=[self.ta.pk]))
        visita = self.iniciar()
        r = self.ver(self.tec, 'planning:mi_agenda')
        self.assertContains(r, reverse('operations:visita_aires', args=[visita.pk]))
        self.assertContains(self.ver(self.coord, 'planning:calendario'), 'bi-thermometer-snow')
        self.assertEqual(self.ver(self.coord, 'planning:cumplimiento', tipo='aires').context['general']['total'], 3)


class VisitaTest(Base):
    def setUp(self):
        self.programar()
        registrar_firma(self.tec)

    def ordenes(self):
        return OrdenPreventiva.objects.filter(aire__tienda=self.ta, fecha_programada=HOY).order_by('aire_id')

    def test_inicio_desde_la_ficha(self):
        r = self.ver(self.tec, 'operations:ficha_aires', self.ta.pk)
        self.assertContains(r, 'Iniciar visita (3 aires)')
        r = self.client.post(reverse('operations:iniciar_aires', args=[self.ta.pk]))
        visita = VisitaAires.objects.get()
        self.assertRedirects(r, reverse('operations:visita_aires', args=[visita.pk]))
        self.assertEqual(visita.revisiones.count(), 3)
        self.assertEqual({o.estado for o in self.ordenes()}, {EstadoOrden.EN_EJECUCION})
        self.assertEqual({o.visita_aires for o in self.ordenes()}, {visita})
        self.assertEqual(EventoProgramacion.objects.filter(tipo=TipoEvento.INICIADA).count(), 3)
        self.assertContains(self.ver(self.tec, 'operations:visita_aires', visita.pk), 'Guardar avance')
        self.assertContains(self.ver(self.tec, 'operations:scanner'), 'Continuar visita')

    def test_solo_entran_los_programados_cuando_se_exige(self):
        nuevo = self.aire(self.ta, 50)
        self.assertNotIn(nuevo.pk, self.iniciar().revisiones.values_list('aire_id', flat=True))

    @NO_EXIGIR
    def test_sin_exigir_entran_todos(self):
        self.aire(self.ta, 50)
        self.assertEqual(self.iniciar().revisiones.count(), 4)

    def test_sin_programacion_no_inicia(self):
        with self.assertRaises(ValueError):
            self.iniciar(self.ta2)
        self.assertFalse(VisitaAires.objects.exists())

    def test_doble_inicio(self):
        visita = self.iniciar()
        self.assertEqual(self.iniciar(), visita)  # el mismo técnico continúa
        with self.assertRaisesMessage(ValueError, 'ya tiene abierta'):
            self.iniciar(tecnico=self.tec_b)
        self.programar([self.otro])
        with self.assertRaisesMessage(ValueError, 'finalízala'):
            self.iniciar(self.ta2)
        for tienda, tecnico in ((self.ta, self.tec_b), (self.ta2, self.tec)):
            with self.assertRaises(IntegrityError), transaction.atomic():
                VisitaAires.objects.create(tienda=tienda, tecnico=tecnico)
        self.assertEqual(VisitaAires.objects.count(), 1)

    def test_visita_completa(self):
        visita = self.iniciar()
        r = self.enviar(visita, extra={'observaciones': 'Todo en orden'})
        self.assertRedirects(r, reverse('operations:pdf_aires', args=[visita.pk]), fetch_redirect_response=False)
        visita.refresh_from_db()
        self.assertTrue(visita.cerrado)
        self.assertEqual({o.estado for o in self.ordenes()}, {EstadoOrden.COMPLETADA})
        self.assertEqual(self.ordenes().first().registro, visita)
        self.assertEqual(visita.revisiones.first().datos['amperaje'], 4.5)
        self.assertEqual(EventoProgramacion.objects.filter(tipo=TipoEvento.COMPLETADA).count(), 3)
        r = self.enviar(visita)  # doble envío
        self.assertEqual(EventoProgramacion.objects.filter(tipo=TipoEvento.COMPLETADA).count(), 3)
        r = self.ver(self.tec, 'operations:mis_intervenciones')
        self.assertEqual(len(r.context['intervenciones']), 1)
        self.assertContains(r, '3 de 3 aires revisados')

    def test_visita_mixta(self):
        visita = self.iniciar()
        a, b, c = self.aires
        sin_motivo = {f'r{b.pk}': {'estado': 'no'}}
        r = self.enviar(visita, **sin_motivo)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Escribe por qué no se revisó.')
        visita.refresh_from_db()
        self.assertFalse(visita.cerrado)
        self.assertEqual({o.estado for o in self.ordenes()}, {EstadoOrden.EN_EJECUCION})
        self.enviar(visita, **{f'r{b.pk}': {'estado': 'no', 'motivo': 'Oficina cerrada'}})
        orden_b = self.ordenes().get(aire=b)
        self.assertEqual(orden_b.estado, EstadoOrden.PROGRAMADA)
        self.assertIsNone(orden_b.visita_aires)
        self.assertIn('Oficina cerrada', orden_b.notas)
        self.assertTrue(orden_b.eventos.filter(tipo=TipoEvento.NO_REVISADA, detalle='Oficina cerrada').exists())
        self.assertEqual(self.ordenes().get(aire=a).estado, EstadoOrden.COMPLETADA)
        self.assertEqual(visita.revisiones.get(aire=b).orden, orden_b)  # el informe conserva el ticket
        self.assertEqual(self.iniciar().revisiones.get().aire, b)  # se puede volver por el pendiente

    def test_reglas_de_cierre_y_nada_se_pierde(self):
        visita = self.iniciar()
        a, b, c = self.aires
        r = self.enviar(visita, extra={'observaciones': 'Nota'}, **{
            f'r{a.pk}': {'estado': 'si'},  # sin ningún dato
            f'r{b.pk}': {'estado': ''},
            f'r{c.pk}': {'estado': 'si', 'amperaje': 'abc', 'voltaje': '220', 'observacion': 'ruido raro'},
        })
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Anota al menos un dato del checklist')
        self.assertContains(r, 'Marca si este aire se revisó o no.')
        self.assertContains(r, 'value="abc"')
        self.assertContains(r, 'ruido raro')
        self.assertEqual(visita.revisiones.get(aire=c).datos, {'voltaje': 220.0, 'observacion': 'ruido raro'})
        visita.refresh_from_db()
        self.assertEqual((visita.cerrado, visita.observaciones), (False, 'Nota'))

    def test_guardar_avance(self):
        visita = self.iniciar()
        a, b, c = self.aires
        r = self.enviar(visita, 'guardar', **{f'r{a.pk}': {'estado': 'si', 'temp_inyeccion': '12,5'},
                                              f'r{b.pk}': {'estado': ''}, f'r{c.pk}': {'estado': 'no'}})
        self.assertRedirects(r, reverse('operations:visita_aires', args=[visita.pk]))
        self.assertEqual(visita.revisiones.get(aire=a).datos, {'temp_inyeccion': 12.5})
        self.assertIsNone(visita.revisiones.get(aire=b).revisado)
        visita.refresh_from_db()
        self.assertFalse(visita.cerrado)
        self.assertContains(self.ver(self.tec, 'operations:visita_aires', visita.pk), '2 de 3 con resultado')

    def test_programador_cierra_visita_abandonada(self):
        visita = self.iniciar()
        r1, r2, r3 = visita.revisiones.order_by('pk')
        self.enviar(visita, 'guardar', **{f'r{r1.aire_id}': {'estado': 'si', 'amperaje': '4'},
                                          f'r{r2.aire_id}': {'estado': 'si'}, f'r{r3.aire_id}': {}})
        url, datos = reverse('planning:programar_aires'), {'accion': 'cerrar_visita', 'visita': visita.pk}
        for quien, codigo in ((self.coord_b, 404), (self.jefe, 302), (self.tec, 302)):  # sin permiso
            self.client.force_login(quien)
            self.assertEqual(self.client.post(url, datos).status_code, codigo)
            visita.refresh_from_db()
            self.assertFalse(visita.cerrado)
        self.assertContains(self.ver(self.coord, 'planning:programar_aires'), 'Visitas en curso')
        self.client.post(url, datos)
        visita.refresh_from_db()
        self.assertTrue(visita.cerrado)
        estados = [OrdenPreventiva.objects.get(pk=r.orden_id).estado for r in (r1, r2, r3)]
        self.assertEqual(estados, [EstadoOrden.COMPLETADA, EstadoOrden.PROGRAMADA, EstadoOrden.PROGRAMADA])
        self.assertIsNone(campo.cerrar_visita_abandonada(visita.pk, self.coord))
        self.assertTrue(self.iniciar(tecnico=self.tec_b).pk)  # la tienda quedó libre

    def test_tecnico_de_otra_zona_puede_hacerla(self):
        visita = self.iniciar(tecnico=self.tec_b)
        self.enviar(visita, tecnico=self.tec_b)
        self.assertEqual({o.estado for o in self.ordenes()}, {EstadoOrden.COMPLETADA})
        self.assertTrue(EventoProgramacion.objects.filter(detalle__contains='estaba asignado a').exists())

    def test_fotos_y_bloqueo_al_cerrar(self):
        visita = self.iniciar()
        url = reverse('operations:subir_foto', args=['aires', visita.pk])
        self.client.force_login(self.tec_b)
        self.assertEqual(self.client.post(url, {'momento': 'antes', 'foto': imagen()}).status_code, 404)
        self.client.force_login(self.tec)
        r = self.client.post(url, {'momento': 'orden', 'foto': imagen()})
        self.assertEqual(r.status_code, 200, r.content)
        self.client.post(url, {'momento': 'orden', 'foto': imagen()})
        self.assertEqual(self.client.post(url, {'momento': 'orden', 'foto': imagen()}).status_code, 400)
        foto = FotoIntervencion.objects.first()
        self.assertEqual(foto.registro, visita)
        for quien, codigo in ((self.tec, 200), (self.coord, 200), (self.jefe, 200), (self.coord_b, 404),
                              (self.tec_b, 403)):
            self.assertEqual(self.ver(quien, 'operations:foto', foto.pk).status_code, codigo, quien)
        self.enviar(visita)
        self.client.force_login(self.tec)
        self.assertEqual(self.client.post(url, {'momento': 'antes', 'foto': imagen()}).status_code, 404)
        self.assertEqual(self.client.post(reverse('operations:eliminar_foto', args=[foto.pk])).status_code, 404)
        visita.refresh_from_db()
        with self.assertRaises(ValidationError):
            fotos.agregar_foto(visita, 'antes', imagen())
        with self.assertRaises(ValidationError):
            fotos.eliminar_foto(foto)

    def test_permisos_de_visita_y_pdf(self):
        visita = self.iniciar()
        for metodo in (self.client.get, self.client.post):
            self.client.force_login(self.tec_b)
            self.assertEqual(metodo(reverse('operations:visita_aires', args=[visita.pk])).status_code, 404)
        self.enviar(visita)
        for quien, codigo in ((self.tec, 200), (self.coord, 200), (self.coord_b, 404), (self.tec_b, 403)):
            self.assertEqual(self.ver(quien, 'operations:pdf_aires', visita.pk).status_code, codigo, quien)


class InformeTest(Base):
    n_aires = 15

    def _pdf(self, cantidad):
        AireAcondicionado.objects.filter(pk__in=[a.pk for a in self.aires[cantidad:]]).update(activo=False)
        self.programar(self.aires[:cantidad])
        visita = self.iniciar()
        for momento in ('antes', 'despues', 'orden'):
            fotos.agregar_foto(visita, momento, imagen())
        extra = {f'r{self.aires[1].pk}': {'estado': 'no', 'motivo': 'Sin acceso'}} if cantidad > 1 else {}
        self.enviar(visita, **extra)
        r = self.ver(self.coord, 'operations:pdf_aires', visita.pk)
        self.assertEqual((r.status_code, r['Content-Type']), (200, 'application/pdf'))
        return ''.join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)

    def test_pdf_con_un_aire(self):
        texto = self._pdf(1)
        self.assertIn(self.aires[0].id_qr, texto)
        self.assertIn('PREVENTIVO DE AIRES', texto.upper())
        self.assertIn('Revisado', texto)

    def test_pdf_con_quince_aires(self):
        texto = self._pdf(15)
        for aire in self.aires:
            self.assertIn(aire.id_qr, texto)
        self.assertIn('Sin acceso', texto)
        self.assertIn('MP-T', texto)


class ReportesTest(Base):
    def test_dashboard_csv_y_zona(self):
        r = self.ver(self.coord, 'analytics:dashboard')
        self.assertFalse(r.context['hay_aires'])
        self.assertNotContains(r, 'cov-card aires"')
        self.programar()
        visita = self.iniciar()
        self.enviar(visita)
        r = self.ver(self.coord, 'analytics:dashboard')
        self.assertTrue(r.context['hay_aires'])
        self.assertEqual(r.context['visitas_conteo'], 1)
        self.assertIsNotNone(r.context['mttr_minutos'])
        self.assertEqual(r.context['cobertura_global']['aires']['hechos'], 3)
        self.assertContains(r, reverse('operations:pdf_aires', args=[visita.pk]))
        self.assertContains(r, '3 aires')
        r = self.ver(self.coord, 'analytics:dashboard', tipo_activo='aires')
        self.assertEqual(r.context['visitas_conteo'], 1)
        for tipo in ('racks', 'unidades', 'plantas'):
            self.assertEqual(self.ver(self.coord, 'analytics:dashboard', tipo_activo=tipo).context['visitas_conteo'], 0)
        csv = b''.join(self.ver(self.coord, 'analytics:exportar').streaming_content).decode()
        self.assertIn('3 aires', csv)
        self.assertIn('Aires acondicionados', csv)
        r = self.ver(self.coord_b, 'analytics:dashboard')
        self.assertEqual(r.context['visitas_conteo'], 0)
        self.assertFalse(r.context['hay_aires'])
        self.assertNotIn('3 aires', b''.join(self.ver(self.coord_b, 'analytics:exportar').streaming_content).decode())

    def test_otros_tipos_siguen_igual(self):
        rack = Rack.objects.create(id_qr='R1', tienda=self.tb, compresores_media=1)
        planta = PlantaElectrica.objects.create(id_qr='P1', tienda=self.tb)
        for equipo, tipo, nombre in ((rack, 'rack', 'Rack'), (planta, 'planta', 'Planta')):
            orden = services.crear_orden_puntual(equipo, HOY, self.coord_b, tecnico=self.tec_b)
            self.assertEqual((tipo_de(orden), tipo_de(equipo), orden.tipo_equipo, orden.equipo), (tipo, tipo, nombre, equipo))
            self.assertEqual(list(OrdenPreventiva.objects.de_equipo(equipo)), [orden])
        r = self.ver(self.tec_b, 'planning:mi_agenda')
        self.assertContains(r, reverse('operations:ficha', args=[rack.pk]))
        self.assertContains(r, reverse('operations:ficha_planta', args=[planta.pk]))
        self.assertNotContains(r, 'Iniciar visita')
