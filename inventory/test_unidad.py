"""Unidad 1 a 1: mismo modelo y flujo de campo que el rack, pero tipo de equipo
propio (nombre, frecuencia, filtros y conteos)."""
import io
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader

from inventory.models import AsignacionTecnico, Compresor, Especialidad, Marca, PlantaElectrica, Rack, Tienda
from operations.models import RegistroActividad, TipoActividad
from planning import services
from planning.models import (
    EstadoOrden, EventoProgramacion, Frecuencia, OrdenPreventiva, PlanMantenimiento, PoliticaFrecuencia,
    TipoEvento, tipo_de,
)
from users.models import Rol
from operations.pruebas import cargar_fotos, registrar_firma


class Base(TestCase):
    def setUp(self):
        crear = get_user_model().objects.create_user
        self.tecnico = crear(username='tec', password='x', rol=Rol.TECNICO)
        self.coord = crear(username='coord', password='x', rol=Rol.COORDINADOR)
        self.jefe = crear(username='jefe', password='x', rol=Rol.JEFE)
        self.tienda = Tienda.objects.create(nombre='Tienda Centro', codigo='T1')
        self.rack = Rack.objects.create(id_qr='RACK-1', tienda=self.tienda, marca='HUSSMANN', compresores_media=2)
        self.planta = PlantaElectrica.objects.create(id_qr='PL-1', tienda=self.tienda)
        AsignacionTecnico.objects.create(tecnico=self.tecnico, tienda=self.tienda, especialidad=Especialidad.RACKS)
        AsignacionTecnico.objects.create(tecnico=self.tecnico, tienda=self.tienda, especialidad=Especialidad.PLANTAS)
        PoliticaFrecuencia.objects.all().delete()
        self.hoy = timezone.localdate()

    def unidad(self, qr='UND-1', temperatura='media', serie_compresor='', **extra):
        media = 1 if temperatura == 'media' else 0
        datos = dict(tienda=self.tienda, clase=Rack.Clase.UNIDAD, marca='FROZZ', refigerante='R-404A',
                     compresores_media=media, compresores_baja=1 - media, potencia_hp=Decimal('4'),
                     capacidad_btu=28806, voltaje='208-230 V', fases=3, corriente_nominal=Decimal('14.3'),
                     corriente_maxima=Decimal('21.8'))
        datos.update(extra)
        unidad = Rack.objects.create(id_qr=qr, **datos)
        Compresor.objects.create(rack=unidad, numero=1, temperatura=temperatura, modelo='INVOTECH YM70E7G-100',
                                 serie=serie_compresor)
        return unidad


class RegistroUnidadTest(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.coord)
        self.url = reverse('inventory:registrar')

    def enviar(self, **extra):
        datos = {'tipo': 'unidad', 'tienda': self.tienda.pk, 'id_qr': ' und-7 ', 'marca': 'FROZZ',
                 'modelo': 'fz-4', 'serie': 'u-001', 'refigerante': 'R-404A', 'ubicacion': 'Terraza',
                 'potencia_hp': '4', 'capacidad_btu': '28806', 'voltaje': '208-230 V', 'fases': '3',
                 'corriente_nominal': '14.3', 'corriente_maxima': '21.8', 'temperatura': 'baja',
                 'compresor_modelo': 'invotech ym70e7g-100', 'compresor_serie': 'cmp-9'}
        datos.update(extra)
        return self.client.post(self.url, datos, follow=True)

    def test_migracion_agrega_frozz_como_marca_de_refrigeracion(self):
        self.assertEqual(Marca.objects.get(nombre='FROZZ').tipo_equipo, 'rack')
        self.assertIn('FROZZ', Marca.para('unidad').values_list('nombre', flat=True))

    def test_formulario_y_tarjetas(self):
        resp = self.client.get(self.url + '?tipo=unidad')
        for texto in ('Unidad 1 a 1', 'bi-fan', 'name="modelo"', 'name="serie"', 'name="temperatura"',
                      'name="compresor_modelo"', 'name="compresor_serie"', 'FROZZ'):
            self.assertContains(resp, texto)
        self.assertNotContains(resp, 'name="compresores_media"')
        rack = self.client.get(self.url + '?tipo=rack')
        for texto in ('name="compresores_media"', 'name="compresores_baja"', 'name="modelo"', 'name="serie"'):
            self.assertContains(rack, texto)
        self.assertNotContains(rack, 'compresor_modelo')

    def test_registro_feliz(self):
        resp = self.enviar()
        self.assertContains(resp, 'Unidad 1 a 1 UND-7 registrada en Tienda Centro')
        u = Rack.objects.get(id_qr='UND-7')
        self.assertEqual((u.clase, u.compresores_media, u.compresores_baja), ('unidad', 0, 1))
        self.assertEqual((u.potencia_hp, u.capacidad_btu, u.fases, u.corriente_maxima),
                         (Decimal('4'), 28806, 3, Decimal('21.8')))
        self.assertEqual(u.registrado_por, self.coord)
        c = u.detalles_compresores.get()
        self.assertEqual((c.numero, c.temperatura, c.modelo, c.serie), (1, 'baja', 'INVOTECH YM70E7G-100', 'CMP-9'))

    def test_campos_opcionales_vacios(self):
        self.enviar(serie='', potencia_hp='', capacidad_btu='', voltaje='', fases='', corriente_nominal='',
                    corriente_maxima='', compresor_serie='', temperatura='media')
        u = Rack.objects.get(id_qr='UND-7')
        self.assertEqual((u.compresores_media, u.compresores_baja, u.potencia_hp, u.fases), (1, 0, None, None))

    def test_obligatorios(self):
        resp = self.enviar(refigerante='', temperatura='', compresor_modelo='')
        form = resp.context['form']
        self.assertEqual({'refigerante', 'temperatura', 'compresor_modelo'}, set(form.errors))
        self.assertFalse(Rack.objects.filter(clase='unidad').exists())

    def test_qr_unico_entre_todos_los_tipos(self):
        resp = self.enviar(id_qr='rack-1')
        self.assertContains(resp, 'Ese código ya está registrado: Rack RACK-1')
        self.enviar()
        resp = self.enviar(serie='otra', compresor_serie='')
        self.assertContains(resp, 'Ese código ya está registrado: Unidad 1 a 1 UND-7')
        verificado = self.client.get(reverse('inventory:verificar_codigo') + '?id_qr=und 7').json()
        self.assertEqual(verificado['mensaje'], 'Ya registrado: Unidad 1 a 1 UND-7 en Tienda Centro')

    def test_serial_de_compresor_duplicado(self):
        Compresor.objects.create(rack=self.rack, numero=1, temperatura='media', serie='CMP-9')
        resp = self.enviar()
        self.assertIn('ya está registrado en el compresor C1 del rack RACK-1',
                      resp.context['form'].errors['compresor_serie'][0])
        self.unidad('UND-2', serie_compresor='CMP-10')
        resp = self.enviar(compresor_serie='cmp 10')
        self.assertIn('de la unidad 1 a 1 UND-2', resp.context['form'].errors['compresor_serie'][0])
        self.assertFalse(Rack.objects.filter(id_qr='UND-7').exists())

    def test_valores_numericos(self):
        resp = self.enviar(corriente_maxima='10')
        self.assertIn('corriente_maxima', resp.context['form'].errors)
        resp = self.enviar(potencia_hp='0', capacidad_btu='0', corriente_nominal='-1', corriente_maxima='0')
        self.assertEqual({'potencia_hp', 'capacidad_btu', 'corriente_nominal', 'corriente_maxima'},
                         set(resp.context['form'].errors))

    def test_clean_exige_un_compresor(self):
        unidad = self.unidad()
        unidad.full_clean()
        for media, baja in ((0, 0), (1, 1), (2, 0)):
            unidad.compresores_media, unidad.compresores_baja = media, baja
            with self.assertRaises(ValidationError):
                unidad.clean()
        self.rack.full_clean(exclude=['refigerante'])  # los racks siguen igual
        self.assertEqual((self.rack.clase, self.rack.nombre_tipo), ('rack', 'Rack'))

    def test_etiquetas_de_marca(self):
        resp = self.client.get(reverse('inventory:marcas'))
        self.assertContains(resp, 'Refrigeración (racks y unidades)')
        self.assertContains(resp, 'Refrigeración y plantas')

    def test_filtros_de_equipos(self):
        self.unidad()
        url = reverse('inventory:equipos')

        def codigos(tipo):
            return {e.id_qr for e in self.client.get(url + f'?tipo={tipo}').context['pagina']}

        self.assertEqual(codigos('rack'), {'RACK-1'})
        self.assertEqual(codigos('unidad'), {'UND-1'})
        self.assertEqual(codigos(''), {'RACK-1', 'UND-1', 'PL-1'})
        self.assertContains(self.client.get(url + '?tipo=unidad'), 'R-404A · 4 HP')


class ProgramacionUnidadTest(Base):
    def setUp(self):
        super().setUp()
        self.und = self.unidad()

    def plan(self, equipo, frecuencia=Frecuencia.MENSUAL):
        return services.crear_plan(equipo, self.coord, frecuencia=frecuencia, fecha_inicio=self.hoy,
                                   tecnico=self.tecnico)[0]

    def test_tipo_de_y_nombres(self):
        plan = self.plan(self.und)
        orden = plan.ordenes.first()
        for algo in (self.und, plan, orden):
            self.assertEqual(tipo_de(algo), 'unidad')
        self.assertEqual(orden.tipo_equipo, 'Unidad 1 a 1')
        self.assertEqual(plan.especialidad, Especialidad.RACKS)
        self.assertEqual(EventoProgramacion.objects.filter(plan=plan).first().tipo_equipo, 'unidad')

    def test_la_regla_de_racks_no_aplica_a_unidades(self):
        services.definir_frecuencia('rack', Frecuencia.SEMANAL, self.jefe)
        self.plan(self.und, Frecuencia.MENSUAL)  # sin regla propia: libre
        with self.assertRaisesMessage(ValidationError, 'los racks'):
            self.plan(self.rack, Frecuencia.MENSUAL)

    def test_la_regla_de_unidades_no_aplica_a_racks(self):
        services.definir_frecuencia('unidad', Frecuencia.TRIMESTRAL, self.jefe)
        self.plan(self.rack, Frecuencia.MENSUAL)
        with self.assertRaisesMessage(ValidationError, 'las unidades 1 a 1'):
            self.plan(self.und, Frecuencia.MENSUAL)
        with self.assertRaises(ValidationError):
            PlanMantenimiento(rack=self.und, frecuencia=Frecuencia.MENSUAL, fecha_inicio=self.hoy).clean()

    def test_ajuste_automatico_en_ambos_sentidos(self):
        rack, und = self.plan(self.rack), self.plan(self.und)

        def frecuencias():
            rack.refresh_from_db()
            und.refresh_from_db()
            return rack.frecuencia, und.frecuencia

        self.assertEqual(services.definir_frecuencia('unidad', Frecuencia.SEMANAL, self.jefe, ajustar_planes=True), 1)
        self.assertEqual(frecuencias(), ('mensual', 'semanal'))
        self.assertEqual(services.definir_frecuencia('rack', Frecuencia.ANUAL, self.jefe, ajustar_planes=True), 1)
        self.assertEqual(frecuencias(), ('anual', 'semanal'))
        self.assertEqual(list(services.planes_fuera_de_regla()), [])
        und.frecuencia = Frecuencia.MENSUAL
        und.save()
        self.assertEqual(list(services.planes_fuera_de_regla()), [und])

    def test_pantalla_de_frecuencias_y_plan(self):
        self.client.force_login(self.jefe)
        url = reverse('planning:frecuencias')
        self.client.post(url, {'rack': 'mensual', 'unidad': 'trimestral', 'planta': ''})
        self.assertEqual(dict(PoliticaFrecuencia.objects.values_list('tipo_equipo', 'frecuencia')),
                         {'rack': 'mensual', 'unidad': 'trimestral'})
        self.assertContains(self.client.get(url), 'Unidades 1 a 1')

        self.client.force_login(self.coord)
        url = reverse('planning:plan_nuevo')
        resp = self.client.get(url)
        self.assertContains(resp, f'value="unidad:{self.und.pk}"')
        self.assertContains(resp, f'value="rack:{self.rack.pk}"')
        self.assertNotContains(resp, f'value="rack:{self.und.pk}"')
        datos = {'equipo': f'unidad:{self.und.pk}', 'frecuencia': 'mensual', 'fecha_inicio': self.hoy.isoformat(),
                 'tecnico': self.tecnico.pk, 'tolerancia_dias': 3, 'duracion_estimada_min': 60}
        self.assertContains(self.client.post(url, datos), 'las unidades 1 a 1')
        self.client.post(url, {**datos, 'frecuencia': 'trimestral'})
        self.assertEqual(PlanMantenimiento.objects.get().rack, self.und)

    def test_masiva_con_mezcla_de_tipos_sin_n_mas_1(self):
        for i in range(30):
            tienda = Tienda.objects.create(nombre=f'Tienda {i}', codigo=f'L{i}')
            Rack.objects.create(id_qr=f'RACK-L{i}', tienda=tienda, compresores_media=1)
            self.unidad(f'UND-L{i}', tienda=tienda)
        services.definir_frecuencia('rack', Frecuencia.MENSUAL, self.jefe)
        services.definir_frecuencia('planta', Frecuencia.MENSUAL, self.jefe)
        with self.assertRaisesMessage(ValidationError, 'las unidades 1 a 1'):
            services.programacion_masiva(self.coord, services.equipos_sin_plan(), None, self.hoy,
                                         tecnico=self.tecnico)
        services.definir_frecuencia('unidad', Frecuencia.TRIMESTRAL, self.jefe)
        equipos = services.equipos_sin_plan()
        with CaptureQueriesContext(connection) as q:
            planes, _ = services.programacion_masiva(self.coord, equipos, None, self.hoy, tecnico=self.tecnico)
        self.assertEqual(planes, len(equipos))
        self.assertLess(len(q), 40)
        self.assertEqual(PlanMantenimiento.objects.filter(rack__clase='unidad', frecuencia='trimestral').count(), 31)
        self.assertEqual(PlanMantenimiento.objects.filter(rack__clase='rack', frecuencia='mensual').count(), 31)
        self.assertEqual(EventoProgramacion.objects.filter(tipo=TipoEvento.PROGRAMADA, tipo_equipo='unidad').count(),
                         OrdenPreventiva.objects.filter(rack__clase='unidad').count())

    def test_equipos_sin_plan_por_tipo(self):
        self.assertEqual(services.equipos_sin_plan('racks'), [self.rack])
        self.assertEqual(services.equipos_sin_plan('unidades'), [self.und])
        self.assertEqual(len(services.equipos_sin_plan()), 3)

    def test_filtros_de_planes_calendario_y_cumplimiento(self):
        for equipo in (self.rack, self.und, self.planta):
            services.crear_orden_puntual(equipo, self.hoy, self.coord, tecnico=self.tecnico)
            self.plan(equipo)
        self.client.force_login(self.coord)
        esperado = {'racks': {'RACK-1'}, 'unidades': {'UND-1'}, 'plantas': {'PL-1'}}
        for tipo, codigos in esperado.items():
            planes = self.client.get(reverse('planning:planes') + f'?tipo={tipo}').context['planes']
            self.assertEqual({p.equipo.id_qr for p in planes}, codigos)
            cal = self.client.get(reverse('planning:calendario') + f'?tipo={tipo}')
            ordenes = [o for semana in cal.context['semanas'] for dia in semana for o in dia['ordenes']]
            self.assertEqual({o.equipo.id_qr for o in ordenes}, codigos)
            self.assertContains(cal, 'Unidades 1 a 1')
            cumplimiento = self.client.get(reverse('planning:cumplimiento') + f'?tipo={tipo}')
            self.assertEqual(len(cumplimiento.context['por_tipo']), 1)
        por_tipo = self.client.get(reverse('planning:cumplimiento')).context['por_tipo']
        self.assertEqual({f['nombre'] for f in por_tipo},
                         {'Racks de refrigeración', 'Unidades 1 a 1', 'Plantas eléctricas'})

    def test_listados_sin_consultas_por_equipo(self):
        self.client.force_login(self.coord)
        urls = [reverse(n) for n in ('planning:calendario', 'planning:cumplimiento', 'planning:planes',
                                     'analytics:dashboard', 'analytics:exportar')]

        def consultas():
            totales = []
            for url in urls:
                with CaptureQueriesContext(connection) as q:
                    resp = self.client.get(url)
                    if resp.streaming:
                        b''.join(resp.streaming_content)
                totales.append(len(q))
            return totales

        def agregar(qr):
            unidad = self.unidad(qr)
            self.plan(unidad)
            services.crear_orden_puntual(unidad, self.hoy, self.coord, tecnico=self.tecnico)
            RegistroActividad.objects.create(rack=unidad, tecnico=self.tecnico, hora_inicio=timezone.now(),
                                             tipo_actividad=TipoActividad.CORRECTIVO)

        agregar('UND-A')
        con_una = consultas()
        for i in range(4):
            agregar(f'UND-B{i}')
        self.assertEqual(consultas(), con_una)


class CampoUnidadTest(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.tecnico)
        registrar_firma(self.tecnico)

    def test_escaner(self):
        und = self.unidad()
        resp = self.client.get(reverse('operations:scanner'))
        self.assertEqual({(e['id_qr'], e['clase']) for e in resp.context['racks_data']},
                         {('RACK-1', 'rack'), ('UND-1', 'unidad')})
        self.assertContains(resp, 'id="btn_unidad"')
        api = self.client.get(reverse('operations:api_rack_qr', args=['und-1'])).json()
        self.assertEqual((api['id'], api['clase']), (und.pk, 'unidad'))

    def test_ficha(self):
        und = self.unidad(serie_compresor='CMP-1')
        resp = self.client.get(reverse('operations:ficha', args=[und.pk]))
        for texto in ('Unidad 1 a 1', 'INVOTECH YM70E7G-100', 'CMP-1', 'Media Temperatura', 'R-404A', '28806 BTU/h',
                      '208-230 V', 'Trifásica', '14,30 A', '21,80 A', '4 HP'):
            self.assertContains(resp, texto)
        rack = self.client.get(reverse('operations:ficha', args=[self.rack.pk]))
        self.assertContains(rack, 'Ficha técnica')
        self.assertNotContains(rack, 'BTU/h')

    def flujo(self, temperatura):
        otra = 'baja' if temperatura == 'media' else 'media'
        und = self.unidad(f'UND-{temperatura}', temperatura)
        services.crear_orden_puntual(und, self.hoy, self.coord, tecnico=self.tecnico)
        self.client.post(reverse('operations:iniciar', args=[und.pk]), {'tipo_actividad': 'preventivo'})
        registro = RegistroActividad.objects.get(rack=und)

        url = reverse('operations:checkin', args=[registro.pk])
        resp = self.client.get(url)
        self.assertContains(resp, 'corriente nominal')
        self.assertContains(resp, 'bi-fan')
        self.assertContains(resp, 'name="corriente1_compresor_1"')
        self.client.post(url, {'corriente1_compresor_1': '14.1'})

        url = reverse('operations:checkout', args=[registro.pk])
        resp = self.client.get(url)
        self.assertContains(resp, 'de la Unidad')
        self.assertContains(resp, f'name="presion_succion_{temperatura}"')
        self.assertNotContains(resp, f'presion_succion_{otra}')
        self.assertNotContains(resp, 'Manifolds')
        self.assertNotContains(resp, 'del rack')

        cargar_fotos(registro)
        resp = self.client.post(url, {'corriente1_compresor_1': '14.2', f'presion_succion_{temperatura}': '33',
                                      'presion_descarga': '250', 'condensador_limpio': 'limpio'})
        self.assertContains(resp, 'Unidad 1 a 1:')
        self.assertContains(resp, 'Escanear otro equipo')
        self.assertEqual(OrdenPreventiva.objects.get(rack=und).estado, EstadoOrden.COMPLETADA)

        pdf = self.client.get(reverse('operations:pdf_rack', args=[registro.pk]))
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf['Content-Type'], 'application/pdf')
        texto = ' '.join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages)
        for esperado in ('Unidad 1 a 1', 'BTU/h', '208-230 V', f'{temperatura.capitalize()} Temperatura'):
            self.assertIn(esperado.lower(), texto.lower())
        for ausente in ('manifolds', f'{otra} temperatura', f'succión {otra}', 'del rack', 'rack /'):
            self.assertNotIn(ausente, texto.lower())

        tiendas = self.client.get(reverse('operations:mis_intervenciones'))
        self.assertContains(tiendas, 'Unidad 1 a 1')

    def test_flujo_completo_media(self):
        self.flujo('media')

    def test_flujo_completo_baja(self):
        self.flujo('baja')

    def test_rack_conserva_su_flujo(self):
        self.client.post(reverse('operations:iniciar', args=[self.rack.pk]), {'tipo_actividad': 'correctivo'})
        registro = RegistroActividad.objects.get(rack=self.rack)
        resp = self.client.get(reverse('operations:checkout', args=[registro.pk]))
        for texto in ('Manifolds y recibidores', 'presion_succion_media', 'presion_succion_baja',
                      'Componentes del Rack', 'Estado condensador del rack'):
            self.assertContains(resp, texto)
        self.assertNotContains(resp, 'Referencia de placa')
        und = self.unidad()
        bloqueo = self.client.get(reverse('operations:ficha', args=[und.pk]))
        self.assertContains(bloqueo, 'Rack con tarea abierta')
        self.assertContains(bloqueo, 'Unidad 1 a 1 que intentaste escanear')


class ReportesUnidadTest(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.coord)
        self.url = reverse('analytics:dashboard')

    def test_sin_unidades_programadas_no_aparece_la_columna(self):
        services.crear_orden_puntual(self.rack, self.hoy, self.coord, tecnico=self.tecnico)
        resp = self.client.get(self.url)
        self.assertFalse(resp.context['hay_unidades'])
        self.assertNotContains(resp, '<th>Unidades 1 a 1')
        self.assertNotContains(resp, 'cov-card unidades"')

    def test_cobertura_separada(self):
        und = self.unidad()
        services.crear_orden_puntual(self.rack, self.hoy, self.coord, tecnico=self.tecnico)
        orden = services.crear_orden_puntual(und, self.hoy, self.coord, tecnico=self.tecnico)
        orden.estado, orden.completada_en = EstadoOrden.COMPLETADA, timezone.now()
        orden.save()
        resp = self.client.get(self.url)
        global_ = resp.context['cobertura_global']
        self.assertEqual((global_['racks']['programados'], global_['racks']['hechos']), (1, 0))
        self.assertEqual((global_['unidades']['programados'], global_['unidades']['hechos']), (1, 1))
        for fila in (resp.context['cobertura_por_zona'][0], resp.context['cobertura_por_tecnico'][0]):
            self.assertEqual((fila['racks_programados'], fila['unidades_programados']), (1, 1))
        self.assertContains(resp, '<th>Unidades 1 a 1')
        self.assertContains(resp, 'cov-card unidades"')

    def test_historial_filtro_y_exportacion(self):
        und = self.unidad()
        ahora = timezone.now()
        for equipo, minutos in ((self.rack, 60), (und, 0)):
            inicio = ahora - timedelta(minutes=minutos)
            RegistroActividad.objects.create(rack=equipo, tecnico=self.tecnico, hora_inicio=inicio, cerrado=True,
                                             hora_fin=inicio + timedelta(minutes=30),
                                             tipo_actividad=TipoActividad.CORRECTIVO)
        for tipo, esperado in (('racks', ['Rack']), ('unidades', ['Unidad 1 a 1']),
                               ('todos', ['Unidad 1 a 1', 'Rack']), ('plantas', [])):
            resp = self.client.get(self.url + f'?tipo_activo={tipo}')
            self.assertEqual([r.tipo_equipo for r in resp.context['historial']], esperado)
            self.assertEqual(resp.context['visitas_conteo'], len(esperado))
        csv = b''.join(self.client.get(reverse('analytics:exportar') + '?tipo_activo=unidades').streaming_content)
        self.assertIn('UND-1,Tienda Centro,Sin zona,Unidad 1 a 1,', csv.decode('utf-8'))
        self.assertNotIn('RACK-1', csv.decode('utf-8'))
