"""Aprobación de las verificaciones: permisos, duplicados, marcas, concurrencia, «no está»,
devolución, vigencia y lo que se ve en las listas."""
from datetime import date, datetime, timedelta

from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from inventory.models import (
    AireAcondicionado, CamaraFrigorifica, Marca, Nevera, PlantaElectrica, Rack, RegistroPlanta,
)
from operations import services as campo
from operations.models import RegistroActividad
from planning.models import OrdenPreventiva, PlanMantenimiento
from servicios.models import ItemServicio, OrdenServicio, TrampaGrasa
from verificaciones import datos, services
from verificaciones.models import Estado, FotoVerificacion, Verificacion
from verificaciones.tests import HOY, Base

FILA = {'rack': 'comp', 'nevera': 'modulo', 'camara': 'evaporador'}


class Aprobacion(Base):

    def enviar(self, equipo, resultado='correcto', tecnico=None, **cambios):
        """Una verificación enviada de un equipo que ya existe, sin pasar por las pantallas."""
        v = self.empezar(equipo, tecnico)
        datos_tecnico = {} if resultado == 'no_esta' else {**v.datos_antes, **cambios}
        Verificacion.objects.filter(pk=v.pk).update(estado=Estado.ENVIADA, resultado=resultado,
                                                    datos_tecnico=datos_tecnico, enviada_en=timezone.now())
        v.refresh_from_db()
        return v

    def proponer(self, tipo='nevera', tienda=None, **post):
        """Un equipo nuevo enviado, con los datos por la misma puerta que usa el técnico."""
        tienda = tienda or self.tienda
        v = services.proponer_nuevo(self.tec, tienda, tipo)
        validos = {
            'rack': {'marca': 'hussmann', 'modelo': 'm9', 'serie': 'r9', 'refigerante': 'R-404A',
                     'compresores_media': '1', 'compresores_baja': '0', 'comp-1-modelo': 'c', 'comp-1-serie': 'c9'},
            'unidad': {'marca': 'copeland', 'modelo': 'u9', 'serie': 'u9', 'refigerante': 'R-404A',
                       'temperatura': 'media', 'compresor_modelo': 'zb', 'compresor_serie': 'uc9'},
            'planta': {'marca': 'cummins', 'modelo': 'p9', 'serie': 'p9', 'capacidad_kva': '50'},
            'aire': {'marca': 'lg', 'modelo': 'a9', 'serie': 'a9', 'tipo': 'cassette', 'ubicacion': 'Cajas'},
            'trampa': {'ubicacion': 'Panadería'},
            'nevera': self.nevera_post(),
            'camara': {'marca': 'bohn', 'modelo': 'k9', 'serie': 'k9', 'temperatura': 'conservacion',
                       'conexion': 'rack', 'rack': f'r{self.rack.pk}', 'defrost': 'resistencia', 'cantidad': '1',
                       'evaporador-1-medida_m': '2', 'evaporador-1-motores': '0'},
        }[tipo]
        self.client.force_login(self.tec)
        self.fotos(v)
        r = self.post(v, **{**validos, 'resultado': 'nuevo', **post})
        v.refresh_from_db()
        self.assertEqual(v.estado, Estado.ENVIADA, r.status_code == 200 and r.context['errores'])
        return v

    def pantalla(self, v, usuario=None):
        self.client.force_login(usuario or self.coord)
        return self.client.get(reverse('verificaciones:revisar', args=[v.pk]))

    def post_de(self, v, **cambios):
        """Lo que enviaría la pantalla de revisión tal como se pinta, con `cambios`."""
        r = self.pantalla(v)
        post = {}
        form = r.context.get('form')
        if form:
            post = {n: ('' if form[n].value() is None else form[n].value()) for n in form.fields}
            for f in r.context['filas']:
                post.update({f"{FILA[v.tipo]}-{f['numero']}-{k}": x for k, x in f.items() if k != 'numero'})
            if v.sin_placa:
                post['sin_placa'] = '1'
        if r.context['cambio']:
            post['confirmar'] = r.context['huella']
        return {**post, **cambios}

    def aprobar(self, v, usuario=None, **cambios):
        post = self.post_de(v, **cambios)
        return services.aprobar(v.pk, usuario or self.coord, post)

    def rechaza(self, v, texto, **cambios):
        post = self.post_de(v, **cambios)
        with self.assertRaises(services.NoAprobado) as error:
            services.aprobar(v.pk, self.coord, post)
        self.assertIn(texto, str(error.exception))
        v.refresh_from_db()
        self.assertNotEqual(v.estado, Estado.APROBADA)
        return error.exception


class AprobarTest(Aprobacion):

    def test_correcto_en_cada_tipo_no_cambia_el_inventario(self):
        for equipo in self.todos:
            with self.subTest(equipo=equipo.id_qr):
                antes = datos.leer(equipo)
                v = self.aprobar(self.enviar(equipo))
                self.assertEqual((v.estado, v.revisada_por, v.datos_finales), (Estado.APROBADA, self.coord, antes))
                self.assertIsNotNone(v.revisada_en)
                equipo.refresh_from_db()
                self.assertEqual(datos.leer(equipo), antes)

    def test_corregir_aplica_y_guarda_lo_que_cambio_la_gestion(self):
        v = self.enviar(self.rack, 'corregir', modelo='DEL-TECNICO', serie='NUEVA')
        r = self.aprobar(v, modelo='del coordinador', **{'comp-2-serie': 'cs2'})
        self.rack.refresh_from_db()
        self.assertEqual((self.rack.modelo, self.rack.serie, self.rack.id_qr, self.rack.tienda, self.rack.activo),
                         ('DEL COORDINADOR', 'NUEVA', 'RACK-A', self.tienda, True))
        self.assertEqual(self.rack.detalles_compresores.get(numero=2).clave_serie, 'CS2')
        self.assertEqual((r.datos_tecnico['modelo'], r.datos_finales['modelo']), ('DEL-TECNICO', 'DEL COORDINADOR'))
        self.assertContains(self.pantalla(r), 'Lo que se corrigió al aprobar')

    def test_nuevo_de_cada_tipo(self):
        for tipo, modelo in (('rack', Rack), ('unidad', Rack), ('planta', PlantaElectrica),
                             ('aire', AireAcondicionado), ('trampa', TrampaGrasa), ('nevera', Nevera),
                             ('camara', CamaraFrigorifica)):
            with self.subTest(tipo=tipo):
                v = self.aprobar(self.proponer(tipo))
                equipo = modelo.objects.get(pk=v.equipo_id)
                self.assertEqual((equipo.id_qr, equipo.tienda, equipo.registrado_por, equipo.activo),
                                 (v.codigo, self.tienda, self.tec, True))
                self.assertEqual(datos.tipo_de_equipo(equipo), tipo)

    def test_marca_nueva_y_codigo_elegido_por_la_gestion(self):
        v = self.aprobar(self.proponer(), codigo=' nev especial 7 ')
        nevera = Nevera.objects.get(pk=v.equipo_id)
        self.assertEqual((nevera.id_qr, v.codigo, nevera.marca), ('NEV ESPECIAL 7', 'NEV ESPECIAL 7', 'MARCA RARA'))
        self.assertEqual(Marca.objects.get(nombre='MARCA RARA').tipo_equipo, 'frio')

    def test_el_codigo_de_un_equipo_existente_no_cambia(self):
        self.aprobar(self.enviar(self.planta), codigo='OTRO', id_qr='OTRO', tienda=self.otra_tienda.pk)
        self.planta.refresh_from_db()
        self.assertEqual((self.planta.id_qr, self.planta.tienda), ('PL-A', self.tienda))

    def test_no_se_aprueba_dos_veces(self):
        v = self.enviar(self.planta)
        post = self.post_de(v)
        services.aprobar(v.pk, self.coord, post)
        with self.assertRaisesMessage(services.NoDisponible, 'Ya se aprobó'):
            services.aprobar(v.pk, self.jefe, post)
        r = self.client.post(reverse('verificaciones:revisar', args=[v.pk]), post, follow=True)
        self.assertContains(r, 'Ya se aprobó')
        with self.assertRaises(services.NoDisponible):
            services.devolver(v.pk, self.coord, 'tarde')

    def test_un_borrador_no_se_aprueba(self):
        v = self.empezar(self.planta)
        with self.assertRaisesMessage(services.NoDisponible, 'no se ha enviado'):
            services.aprobar(v.pk, self.coord, {})

    def test_datos_incompletos_no_se_aprueban(self):
        v = self.enviar(self.planta, 'corregir')
        e = self.rechaza(v, 'Revisa', capacidad_kva='')
        self.assertIn('capacidad_kva', e.form.errors)
        r = self.client.post(reverse('verificaciones:revisar', args=[v.pk]), self.post_de(v, marca=''))
        self.assertContains(r, 'Revisa los campos marcados')


class ConcurrenciaTest(Aprobacion):

    def test_si_el_equipo_cambio_pide_confirmar(self):
        v = self.enviar(self.planta, 'corregir', modelo='DEL-TECNICO')
        viejo = self.post_de(v)
        PlantaElectrica.objects.filter(pk=self.planta.pk).update(modelo='CAMBIADO')
        with self.assertRaises(services.NoAprobado) as error:
            services.aprobar(v.pk, self.coord, viejo)
        self.assertTrue(error.exception.cambio)
        self.planta.refresh_from_db()
        self.assertEqual(self.planta.modelo, 'CAMBIADO')
        r = self.pantalla(v)
        self.assertContains(r, 'CAMBIADO')
        self.assertContains(r, 'name="confirmar"')
        confirmado = self.post_de(v)
        PlantaElectrica.objects.filter(pk=self.planta.pk).update(modelo='OTRA VEZ')
        with self.assertRaises(services.NoAprobado):
            services.aprobar(v.pk, self.coord, confirmado)  # cambió después de mirarlo
        self.aprobar(v)
        self.planta.refresh_from_db()
        self.assertEqual(self.planta.modelo, 'DEL-TECNICO')

    def test_correcto_confirmado_no_devuelve_el_dato_viejo(self):
        v = self.enviar(self.planta)
        PlantaElectrica.objects.filter(pk=self.planta.pk).update(modelo='CAMBIADO')
        r = self.client.post(reverse('verificaciones:revisar', args=[v.pk]), {})
        self.assertEqual(r.status_code, 302)  # sin sesión de gestión no hace nada
        self.aprobar(v)
        self.planta.refresh_from_db()
        self.assertEqual(self.planta.modelo, 'CAMBIADO')


class DuplicadosTest(Aprobacion):

    def test_codigo_ya_usado(self):
        v = self.proponer()
        self.rechaza(v, 'Ese código ya está registrado', codigo='nev a')
        otra = services.proponer_nuevo(self.tec2, self.tienda, 'nevera')
        self.rechaza(v, 'propuesto', codigo=otra.codigo)
        self.rechaza(v, 'Escribe el código', codigo=' - ')

    def test_serial_de_equipo_y_de_compresor(self):
        v = self.proponer('rack', serie='s1')
        self.rechaza(v, 'con el serial S1')
        self.assertFalse(Rack.objects.filter(id_qr=v.codigo).exists())
        self.rechaza(v, 'CS 1', serie='libre', **{'comp-1-serie': 'cs 1'})
        u = self.proponer('unidad', compresor_serie='cs1')
        self.rechaza(u, 'CS1')

    def test_al_corregir_solo_revisa_lo_que_cambia(self):
        gemela = PlantaElectrica.objects.create(id_qr='PL-B', tienda=self.tienda, marca='CUMMINS', modelo='P1',
                                                serie='PS1', capacidad_kva=1)
        self.aprobar(self.enviar(self.planta, 'corregir', modelo='P2'))  # el duplicado viejo no frena
        v = self.enviar(gemela, 'corregir', serie='XX')
        self.aprobar(v)
        v2 = self.enviar(gemela, 'corregir', serie='ps1')
        self.rechaza(v2, 'con el serial PS1')

    def test_sin_serial_mismo_modelo_y_ubicacion(self):
        PlantaElectrica.objects.filter(pk=self.planta.pk).update(ubicacion='Patio')
        v = self.proponer('planta', sin_placa='1', modelo='p1', serie='', ubicacion='patio')
        self.rechaza(v, 'Parece un equipo ya registrado')

    def test_otra_zona_no_dice_cual(self):
        Rack.objects.create(id_qr='LEJOS', tienda=self.otra_tienda, compresores_media=1)
        e = self.rechaza(self.proponer(), 'otra zona', codigo='LEJOS')
        self.assertNotIn('Beta', str(e))


class MarcaTest(Aprobacion):

    def usos(self, marca):
        return {u for u in ('rack', 'planta', 'aire', 'frio') if Marca.para(u).filter(pk=marca.pk).exists()}

    def test_ampliar_nunca_quita_un_uso(self):
        combinaciones = [(t, a) for t in ('rack', 'planta', 'ambos', 'frio') for a in (False, True)]
        combinaciones.append(('aire', True))
        for n, (tipo, para_aires) in enumerate(combinaciones):
            for uso in ('rack', 'planta', 'aire', 'frio'):
                with self.subTest(tipo=tipo, para_aires=para_aires, uso=uso):
                    marca = Marca.objects.create(nombre=f'M{n}{uso}', tipo_equipo=tipo, para_aires=para_aires)
                    antes = self.usos(marca)
                    services.asegurar_marca(f'm{n}{uso}', uso, self.coord)
                    marca.refresh_from_db()
                    self.assertLessEqual(antes | {uso}, self.usos(marca))
                    if uso in antes:
                        self.assertEqual((marca.tipo_equipo, marca.para_aires), (tipo, para_aires))

    def test_casos_concretos(self):
        for tipo, uso, esperado in (('planta', 'rack', ('ambos', False)), ('rack', 'planta', ('ambos', False)),
                                    ('aire', 'rack', ('rack', True)), ('frio', 'rack', ('rack', False)),
                                    ('rack', 'aire', ('rack', True))):
            marca = Marca.objects.create(nombre=f'{tipo}-{uso}', tipo_equipo=tipo)
            services.asegurar_marca(marca.nombre, uso, self.coord)
            marca.refresh_from_db()
            self.assertEqual((marca.tipo_equipo, marca.para_aires), esperado, f'{tipo}->{uso}')

    def test_la_crea_con_su_tipo(self):
        for uso in ('rack', 'planta', 'aire', 'frio'):
            services.asegurar_marca(f'NUEVA {uso.upper()}', uso, self.coord)
            self.assertEqual(Marca.objects.get(nombre=f'NUEVA {uso.upper()}').tipo_equipo, uso)

    def test_inactiva_da_error_y_no_la_reactiva(self):
        Marca.objects.create(nombre='VIEJA', tipo_equipo='planta', activo=False)
        v = self.enviar(self.planta, 'corregir', marca='VIEJA')
        self.rechaza(v, 'desactivada')
        self.assertFalse(Marca.objects.get(nombre='VIEJA').activo)
        with self.assertRaises(ValidationError):
            services.asegurar_marca('vie-ja', 'planta', self.coord)

    def test_usa_la_escritura_del_catalogo(self):
        v = self.aprobar(self.enviar(self.planta, 'corregir', marca='CUM-MINS'))
        self.assertEqual(v.datos_finales['marca'], 'CUMMINS')

    def test_nada_queda_si_falla_despues_de_crear_la_marca(self):
        v = self.proponer(serie='NS1', marca='hussmann')
        self.rechaza(v, 'serial')
        v2 = self.proponer('planta', marca='inventada', serie='', sin_placa='1', modelo='')
        PlantaElectrica.objects.create(id_qr=v2.codigo, tienda=self.tienda)
        self.rechaza(v2, 'código')
        self.assertFalse(Marca.objects.filter(nombre='INVENTADA').exists())


class RackPropuestoTest(Aprobacion):

    def test_primero_el_rack(self):
        rack = self.proponer('rack')
        nevera = self.proponer(conexion='rack', rack=f'v{rack.pk}')
        e = self.rechaza(nevera, 'Primero hay que aprobar')
        self.assertEqual(e.enlace, (reverse('verificaciones:revisar', args=[rack.pk]), rack.codigo))
        r = self.client.post(reverse('verificaciones:revisar', args=[nevera.pk]), self.post_de(nevera))
        self.assertContains(r, e.enlace[0])
        rack = self.aprobar(rack)
        v = self.aprobar(nevera)
        self.assertEqual(Nevera.objects.get(pk=v.equipo_id).rack_id, rack.equipo_id)


class NoEstaTest(Aprobacion):

    def test_queda_inactivo_y_conserva_historial(self):
        RegistroActividad.objects.create(rack=self.unidad, tecnico=self.tec, tipo_actividad='preventivo',
                                         hora_inicio=timezone.now(), cerrado=True)
        CamaraFrigorifica.objects.filter(pk=self.camara.pk).update(activo=False)
        self.aprobar(self.enviar(self.unidad, 'no_esta'))
        self.unidad.refresh_from_db()
        self.assertFalse(self.unidad.activo)
        self.assertEqual(self.unidad.registros.count(), 1)

    def test_con_trabajo_abierto_no(self):
        def orden(**item):
            o = OrdenServicio.objects.create(tipo='aceite', tienda=self.tienda, tecnico=self.tec,
                                             fecha_programada=HOY, estado='en_ejecucion')
            ItemServicio.objects.create(orden=o, **item)

        casos = [
            (self.unidad, 'intervención sin cerrar', lambda: RegistroActividad.objects.create(
                rack=self.unidad, tecnico=self.tec, tipo_actividad='correctivo', hora_inicio=timezone.now())),
            (self.rack, 'orden de servicio', lambda: orden(rack=self.rack)),
            (self.trampa, 'orden de servicio', lambda: orden(trampa=self.trampa)),
            (self.planta, 'revisión sin cerrar', lambda: RegistroPlanta.objects.create(
                planta=self.planta, tecnico=self.tec, fecha=HOY)),
            (self.aire, 'visita de aires', lambda: campo.iniciar_visita_aires(self.tec, self.tienda)),
        ]
        for equipo, texto, abrir in casos:
            with self.subTest(equipo=equipo.id_qr):
                v = self.enviar(equipo, 'no_esta')
                abrir()
                self.rechaza(v, texto)
                equipo.refresh_from_db()
                self.assertTrue(equipo.activo)

    def test_rack_con_neveras_conectadas(self):
        v = self.enviar(self.rack, 'no_esta')
        self.rechaza(v, 'conectadas')
        Nevera.objects.filter(pk=self.nevera.pk).update(activo=False)
        self.aprobar(v)


class DevolverTest(Aprobacion):

    def test_motivo_obligatorio_el_tecnico_lo_ve_y_reenvia(self):
        v = self.enviar(self.planta)
        self.client.force_login(self.coord)
        url = reverse('verificaciones:devolver', args=[v.pk])
        r = self.client.post(url, {'motivo': '   '})
        self.assertContains(r, 'data-abrir')
        r = self.client.post(url, {'motivo': 'Falta la foto clara'})
        self.assertRedirects(r, reverse('verificaciones:por_aprobar'))
        v.refresh_from_db()
        self.assertEqual((v.estado, v.motivo, v.revisada_por), (Estado.DEVUELTA, 'Falta la foto clara', self.coord))
        self.client.force_login(self.tec)
        for nombre, args in (('detalle', [v.pk]), ('tienda', [self.tienda.pk]), ('tiendas', [])):
            self.assertContains(self.client.get(reverse(f'verificaciones:{nombre}', args=args)),
                                'Falta la foto clara')
        self.fotos(v)
        self.post(v, resultado='correcto')
        self.assertTrue(self.enviada(v))
        self.assertContains(self.pantalla(v), 'Se había devuelto')

    def test_lo_devuelto_tambien_se_aprueba(self):
        v = self.enviar(self.planta)
        services.devolver(v.pk, self.coord, 'revisa')
        self.assertEqual(self.aprobar(v).estado, Estado.APROBADA)


class PermisosGestionTest(Aprobacion):

    def test_solo_la_gestion_de_la_zona(self):
        v = self.enviar(self.planta)
        revisar = reverse('verificaciones:revisar', args=[v.pk])
        devolver = reverse('verificaciones:devolver', args=[v.pk])
        self.client.force_login(self.coord_ajeno)
        self.assertEqual(self.client.get(revisar).status_code, 404)
        self.assertEqual(self.client.post(revisar, {}).status_code, 404)
        self.assertEqual(self.client.post(devolver, {'motivo': 'x'}).status_code, 404)
        self.assertNotContains(self.client.get(reverse('verificaciones:por_aprobar')), 'PL-A')
        for accion in (lambda: services.aprobar(v.pk, self.coord_ajeno, {}),
                       lambda: services.devolver(v.pk, self.coord_ajeno, 'x')):
            with self.assertRaises(services.NoDisponible):
                accion()
        self.client.force_login(self.tec)
        for url in (revisar, reverse('verificaciones:por_aprobar')):
            self.assertEqual(self.client.get(url).status_code, 302)
        self.assertEqual(self.client.post(revisar, {}).status_code, 302)
        v.refresh_from_db()
        self.assertEqual(v.estado, Estado.ENVIADA)
        self.assertContains(self.pantalla(v, self.jefe), 'Aprobar')

    def test_lista_con_filtros_y_sin_consultas_por_fila(self):
        self.enviar(self.planta)
        self.enviar(self.rack)
        self.client.force_login(self.jefe)
        url = reverse('verificaciones:por_aprobar')

        def codigos(**q):
            return [v.codigo for v in self.client.get(url, q).context['pagina']]

        self.assertEqual(codigos(), ['PL-A', 'RACK-A'])
        self.assertEqual(codigos(tipo='rack'), ['RACK-A'])
        self.assertEqual(codigos(zona=self.otra_zona.pk), [])
        self.assertEqual(codigos(zona=self.zona.pk, tienda=self.tienda.pk), ['PL-A', 'RACK-A'])
        self.assertEqual(codigos(tienda=self.otra_tienda.pk), [])
        self.assertEqual(codigos(estado='devuelta'), [])
        with CaptureQueriesContext(connection) as antes:
            self.client.get(url)
        self.enviar(self.unidad)
        self.enviar(self.nevera, tecnico=self.tec2)
        with CaptureQueriesContext(connection) as despues:
            self.client.get(url)
        self.assertEqual(len(antes), len(despues))

    def test_contador_del_menu(self):
        self.enviar(self.planta)
        self.enviar(self.rack)

        def pendientes(usuario):
            self.client.force_login(usuario)
            r = self.client.get(reverse('inventory:equipos'))
            return [i['pendientes'] for a in r.context['menu_areas'] for i in a['items']
                    if i['vista'] == 'verificaciones:por_aprobar']

        self.assertEqual(pendientes(self.coord), [2])
        self.assertEqual(pendientes(self.coord_ajeno), [0])
        self.assertEqual(pendientes(self.tec), [])

    def test_pantalla_de_cada_tipo_resalta_lo_distinto(self):
        cambios = {'RACK-A': 'modelo', 'UND-A': 'modelo', 'PL-A': 'modelo', 'AIRE-A': 'modelo',
                   'TG-A': 'ubicacion', 'NEV-A': 'modelo', 'CAM-A': 'modelo'}
        for equipo in self.todos:
            with self.subTest(equipo=equipo.id_qr):
                v = self.enviar(equipo, 'corregir', **{cambios[equipo.id_qr]: 'Distinto'})
                Verificacion.objects.filter(pk=v.pk).update(sin_placa=equipo is self.planta)
                r = self.pantalla(v)
                filas = [f for f in r.context['filas_comparacion'] if f['cambio']]
                self.assertEqual([f['despues'] for f in filas], ['Distinto'])
                self.assertContains(r, 'Cambió')
                self.assertContains(r, 'id="form-equipo"')
                self.assertEqual('Placa ilegible o sin placa: revisa' in r.content.decode(), equipo is self.planta)

    def test_equipo_nuevo_se_muestra_sin_antes(self):
        r = self.pantalla(self.proponer())
        for texto in ('Cambió', 'Antes', '{#'):
            self.assertNotContains(r, texto)

    def test_no_esta_pausa_planes_y_cancela_preventivos(self):
        plan = PlanMantenimiento.objects.create(planta=self.planta, fecha_inicio=timezone.localdate())
        orden = OrdenPreventiva.objects.create(plan=plan, planta=self.planta, tienda=self.planta.tienda,
                                               fecha_programada=timezone.localdate() + timedelta(days=5),
                                               fecha_original=timezone.localdate() + timedelta(days=5))
        hecha = OrdenPreventiva.objects.create(planta=self.planta, tienda=self.planta.tienda, estado='completada',
                                               fecha_programada=timezone.localdate() - timedelta(days=30),
                                               fecha_original=timezone.localdate() - timedelta(days=30))
        services.aprobar(self.enviar(self.planta, 'no_esta').pk, self.coord, {})
        for fila in (plan, orden, hecha, self.planta):
            fila.refresh_from_db()
        self.assertEqual((plan.activo, orden.estado, hecha.estado, self.planta.activo),
                         (False, 'cancelada', 'completada', False))
        self.assertIn('no está en la tienda', orden.notas)

    def test_no_esta_y_fotos(self):
        v = self.empezar(self.rack)
        self.fotos(v)
        self.post(v, resultado='correcto')
        r = self.pantalla(v)
        for foto in FotoVerificacion.objects.filter(verificacion=v):
            self.assertContains(r, f'href="{foto.url}"')
        r = self.pantalla(self.enviar(self.planta, 'no_esta'))
        self.assertContains(r, 'queda inactivo')
        self.assertNotContains(r, 'name="marca"')


class VigenciaTest(Aprobacion):

    def aprobada(self, equipo, fecha, resultado='correcto'):
        momento = timezone.make_aware(datetime.combine(fecha, datetime.min.time().replace(hour=12)))
        Verificacion.objects.create(
            tienda=equipo.tienda, tipo=datos.tipo_de_equipo(equipo), equipo_id=equipo.pk, codigo=equipo.id_qr,
            tecnico=self.tec, estado=Estado.APROBADA, resultado=resultado, revisada_en=momento, enviada_en=momento)

    def estado(self, equipo, hoy=None):
        return services.situaciones([equipo], hoy)[(datos.tipo_de_equipo(equipo), equipo.pk)].estado

    def test_seis_meses_calendario(self):
        for aprobada, vence in ((date(2027, 1, 13), date(2027, 7, 13)), (date(2027, 8, 31), date(2028, 2, 29)),
                                (date(2026, 8, 31), date(2027, 2, 28)), (date(2027, 12, 31), date(2028, 6, 30)),
                                (date(2027, 6, 30), date(2027, 12, 30))):
            self.assertEqual(services.vence_el(aprobada), vence, aprobada)

    def test_limites(self):
        self.aprobada(self.rack, date(2027, 1, 13))  # vence el 13 de julio
        for hoy, esperado in ((date(2027, 6, 27), 'verificado'), (date(2027, 6, 28), 'por_vencer'),
                              (date(2027, 7, 13), 'por_vencer'), (date(2027, 7, 14), 'vencido')):
            self.assertEqual(self.estado(self.rack, hoy), esperado, hoy)

    def test_cual_cuenta(self):
        self.assertEqual(self.estado(self.planta), 'sin_verificar')
        self.aprobada(self.planta, HOY, 'no_esta')
        self.assertEqual(self.estado(self.planta), 'sin_verificar')
        self.aprobada(self.planta, HOY - timedelta(days=400))
        self.assertEqual(self.estado(self.planta), 'vencido')
        self.aprobada(self.planta, HOY)
        self.assertEqual(self.estado(self.planta), 'verificado')
        v = self.enviar(self.planta)
        self.assertEqual(self.estado(self.planta), 'por_aprobar')
        services.devolver(v.pk, self.coord, 'x')
        self.assertEqual(self.estado(self.planta), 'verificado')

    def test_en_bloque_es_una_consulta(self):
        with self.assertNumQueries(1):
            self.assertEqual(len(services.situaciones(self.todos)), 7)

    def test_columna_y_filtro_del_inventario(self):
        self.aprobada(self.rack, HOY)
        self.aprobada(self.planta, HOY - timedelta(days=400))
        self.enviar(self.aire)
        self.client.force_login(self.coord)
        url = reverse('inventory:equipos')
        for filtro, codigos in (('verificado', {'RACK-A'}), ('vencido', {'PL-A'}), ('por_aprobar', {'AIRE-A'}),
                                ('por_vencer', set()), ('sin_verificar', {'UND-A', 'TG-A', 'NEV-A', 'CAM-A'})):
            r = self.client.get(url, {'verificacion': filtro})
            self.assertEqual({e.id_qr for e in r.context['pagina']}, codigos, filtro)
        self.assertContains(self.client.get(url), 'Sin verificar')

    def test_aviso_sin_bloquear_en_fichas_y_tienda(self):
        for equipo in (self.rack, self.planta, self.aire):
            self.aprobada(equipo, HOY - timedelta(days=400))
        for url, args in (('operations:ficha', [self.rack.pk]), ('operations:ficha_planta', [self.planta.pk]),
                          ('operations:ficha_aires', [self.tienda.pk]),
                          ('verificaciones:tienda', [self.tienda.pk])):
            with self.subTest(url=url):
                self.assertContains(self.client.get(reverse(url, args=args)), 'verificación de datos venció')
        r = self.client.post(reverse('operations:iniciar_planta', args=[self.planta.pk]))
        self.assertEqual(r.status_code, 302)
