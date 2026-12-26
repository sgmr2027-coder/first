"""Zonas: qué ve y qué puede tocar cada rol. Zona A = del coordinador; zona B = ajena."""
import io
from datetime import timedelta

from PIL import Image

from django.contrib.messages import get_messages
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from django.contrib.auth import get_user_model

from inventory.models import (
    AsignacionTecnico, Compresor, Especialidad, Marca, PlantaElectrica, Rack, RegistroPlanta, Tienda, Zona,
)
from operations.models import FotoIntervencion, MomentoFoto, RegistroActividad, TipoActividad
from planning import services
from planning.forms import OrdenPuntualForm, ProgramacionMasivaForm
from planning.models import (
    EstadoOrden, EventoProgramacion, Frecuencia, OrdenPreventiva, PlanMantenimiento, PoliticaFrecuencia,
)
from transportes.models import Estado, TipoRegistro, Transporte
from users.models import Rol
from users.zonas import zonas_visibles

User = get_user_model()


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        PoliticaFrecuencia.objects.all().delete()
        cls.za = Zona.objects.create(nombre='Magdalena')
        cls.zb = Zona.objects.create(nombre='Sur')
        cls.ta = Tienda.objects.create(nombre='Tienda Alfa', codigo='A1', zona=cls.za)
        cls.tb = Tienda.objects.create(nombre='Tienda Bravo', codigo='B1', zona=cls.zb)
        cls.tn = Tienda.objects.create(nombre='Tienda Nadie', codigo='N1')
        cls.coord = cls.usuario('coord_a', Rol.COORDINADOR, 'Ana', cls.za)
        cls.coord_b = cls.usuario('coord_b', Rol.COORDINADOR, 'Beto', cls.zb)
        cls.libre = cls.usuario('coord_libre', Rol.COORDINADOR, 'Lina')
        cls.trans = cls.usuario('trans', Rol.COORDINADOR_TRANSVERSAL, 'Tere', cls.za)
        cls.jefe = cls.usuario('jefe', Rol.JEFE, 'Julio', cls.za)
        cls.plan_u = cls.usuario('planeacion', Rol.PLANEACION, 'Pablo')
        cls.tec_a = cls.usuario('tec_a', Rol.TECNICO, 'Tadeo', cls.za)
        cls.tec_b = cls.usuario('tec_b', Rol.TECNICO, 'Ulises', cls.zb)
        cls.tec_0 = cls.usuario('tec_0', Rol.TECNICO, 'Vera')

        cls.ra = Rack.objects.create(id_qr='RACK-ALFA', tienda=cls.ta, compresores_media=1)
        cls.rb = Rack.objects.create(id_qr='RACK-BRAVO', tienda=cls.tb, compresores_media=1, marca='COPELAND',
                                     serie='SER-BRAVO')
        cls.rn = Rack.objects.create(id_qr='RACK-NADIE', tienda=cls.tn, compresores_media=1)
        cls.pa = PlantaElectrica.objects.create(id_qr='PL-ALFA', tienda=cls.ta)
        cls.pb = PlantaElectrica.objects.create(id_qr='PL-BRAVO', tienda=cls.tb)

        hoy = timezone.localdate()
        cls.manana = hoy + timedelta(days=1)
        while cls.manana.weekday() >= 5:  # la programación masiva solo usa días hábiles
            cls.manana += timedelta(days=1)
        cls.plan_a, cls.oa = cls.plan_de(cls.ra, cls.tec_a, cls.coord)
        cls.plan_b, cls.ob = cls.plan_de(cls.rb, cls.tec_b, cls.coord_b)
        cls.plan_pb, cls.opb = cls.plan_de(cls.pb, cls.tec_b, cls.coord_b)
        cls.on = services.crear_orden_puntual(cls.rn, cls.manana, cls.trans, tecnico=cls.tec_0)

        cls.reg_a = cls.visita(cls.ra, cls.tec_a)
        cls.reg_b = cls.visita(cls.rb, cls.tec_b)
        cls.regp_b = RegistroPlanta.objects.create(planta=cls.pb, tecnico=cls.tec_b, fecha=hoy, cerrado=True,
                                                   hora_fin=timezone.now())
        cls.foto_a = cls.foto(registro_rack=cls.reg_a)
        cls.foto_b = cls.foto(registro_rack=cls.reg_b)
        cls.foto_pb = cls.foto(registro_planta=cls.regp_b)

    @staticmethod
    def usuario(username, rol, nombre, *zonas):
        u = User.objects.create_user(username=username, password='x', rol=rol, first_name=nombre, last_name='Prueba')
        u.zonas.set(zonas)
        return u

    @classmethod
    def plan_de(cls, equipo, tecnico, creador):
        plan, _ = services.crear_plan(equipo, creador, frecuencia=Frecuencia.MENSUAL, fecha_inicio=cls.manana,
                                      tecnico=tecnico, evitar_domingos=False)
        return plan, plan.ordenes.order_by('fecha_programada').first()

    @staticmethod
    def visita(rack, tecnico):
        return RegistroActividad.objects.create(rack=rack, tecnico=tecnico, tipo_actividad=TipoActividad.CORRECTIVO,
                                                hora_inicio=timezone.now(), hora_fin=timezone.now(), cerrado=True)

    @staticmethod
    def foto(**registro):
        jpg = io.BytesIO()
        Image.new('RGB', (4, 4), 'white').save(jpg, 'JPEG')
        return FotoIntervencion.objects.create(momento=MomentoFoto.ANTES, imagen=jpg.getvalue(), ancho=4, alto=4,
                                               tamano=len(jpg.getvalue()), **registro)

    def entrar(self, usuario):
        self.client.force_login(User.objects.get(pk=usuario.pk))

    def ver(self, nombre, *args, **params):
        return self.client.get(reverse(nombre, args=args), params)

    def mensajes(self, resp):
        return [str(m) for m in get_messages(resp.wsgi_request)]


class VisibilidadTest(Base):
    def test_quien_ve_que(self):
        self.assertEqual(zonas_visibles(User.objects.get(pk=self.coord.pk)), {self.za.pk})
        for u in (self.libre, self.trans, self.jefe, self.plan_u, self.tec_a):
            self.assertIsNone(zonas_visibles(User.objects.get(pk=u.pk)), u.username)

    def test_las_zonas_se_consultan_una_vez(self):
        u = User.objects.get(pk=self.coord.pk)
        with self.assertNumQueries(1):
            zonas_visibles(u), zonas_visibles(u), zonas_visibles(u)
        with self.assertNumQueries(0):
            zonas_visibles(User(rol=Rol.JEFE))


class CalendarioYOrdenesTest(Base):
    def test_calendario_solo_su_zona(self):
        self.entrar(self.coord)
        r = self.ver('planning:calendario', mes=f'{self.manana:%Y-%m}')
        self.assertContains(r, self.oa.ticket)
        for o in (self.ob, self.opb, self.on):
            self.assertNotContains(r, o.ticket)
        self.assertEqual([z.pk for z in r.context['zonas']], [self.za.pk])
        # Filtrar por la zona ajena no muestra nada.
        r = self.ver('planning:calendario', mes=f'{self.manana:%Y-%m}', zona=self.zb.pk)
        self.assertEqual(r.context['kpis']['total'], 0)

    def test_backlog_de_vencidos_tambien_se_limita(self):
        ayer = timezone.localdate() - timedelta(days=30)
        OrdenPreventiva.objects.filter(pk=self.ob.pk).update(fecha_programada=ayer, fecha_limite=ayer)
        self.entrar(self.coord)
        self.assertEqual(list(self.ver('planning:calendario').context['backlog']), [])

    def test_buscar_ticket_de_otra_zona_es_como_si_no_existiera(self):
        self.entrar(self.coord)
        r = self.ver('planning:calendario', ticket=self.ob.ticket)
        self.assertEqual(r.status_code, 200)
        self.assertIn(f'No existe el ticket {self.ob.ticket}.', self.mensajes(r))
        r = self.ver('planning:calendario', ticket=self.oa.ticket)
        self.assertRedirects(r, reverse('planning:orden', args=[self.oa.pk]))

    def test_detalle_fuera_de_zona_404(self):
        self.entrar(self.coord)
        self.assertEqual(self.ver('planning:orden', self.oa.pk).status_code, 200)
        for o in (self.ob, self.opb, self.on):
            self.assertEqual(self.ver('planning:orden', o.pk).status_code, 404)

    def test_post_sobre_orden_ajena_no_cambia_nada(self):
        self.entrar(self.coord)
        antes = OrdenPreventiva.objects.values().get(pk=self.ob.pk)
        eventos = EventoProgramacion.objects.count()
        for datos in ({'accion': 'reprogramar', 'fecha': self.manana + timedelta(days=9), 'motivo': 'x'},
                      {'accion': 'asignar', 'tecnico': self.tec_a.pk},
                      {'accion': 'cancelar', 'motivo': 'x'}):
            r = self.client.post(reverse('planning:orden', args=[self.ob.pk]), datos)
            self.assertEqual(r.status_code, 404, datos)
        self.assertEqual(OrdenPreventiva.objects.values().get(pk=self.ob.pk), antes)
        self.assertEqual(EventoProgramacion.objects.count(), eventos)

    def test_historial_del_equipo_no_muestra_otra_zona(self):
        # El equipo se trasladó: la orden vieja quedó en una tienda de la zona B.
        vieja = services.crear_orden_puntual(self.ra, self.manana, self.trans, tecnico=self.tec_a)
        OrdenPreventiva.objects.filter(pk=vieja.pk).update(tienda=self.tb)
        self.entrar(self.coord)
        historial = self.ver('planning:orden', self.oa.pk).context['historial']
        self.assertNotIn(vieja.pk, [o.pk for o in historial])

    def test_coordinador_sin_zona_transversal_y_jefe_ven_todo(self):
        for usuario in (self.libre, self.trans, self.jefe):
            self.entrar(usuario)
            r = self.ver('planning:calendario', mes=f'{self.manana:%Y-%m}')
            for o in (self.oa, self.ob, self.opb, self.on):
                self.assertContains(r, o.ticket)
                self.assertEqual(self.ver('planning:orden', o.pk).status_code, 200)
            self.assertEqual(len(r.context['zonas']), 2)

    def test_generar_solo_sus_planes(self):
        OrdenPreventiva.objects.filter(plan__in=[self.plan_a, self.plan_b]).delete()
        self.entrar(self.coord)
        self.client.post(reverse('planning:generar'))
        self.assertTrue(self.plan_a.ordenes.exists())
        self.assertFalse(self.plan_b.ordenes.exists())


class PlanesTest(Base):
    def test_listado_y_equipos_sin_plan(self):
        self.entrar(self.coord)
        r = self.ver('planning:planes', estado='todos')
        self.assertEqual([p.pk for p in r.context['planes']], [self.plan_a.pk])
        self.assertEqual(r.context['sin_plan'], [self.pa])
        self.assertNotContains(r, 'RACK-BRAVO')
        self.assertEqual(self.ver('planning:planes', zona=self.zb.pk).context['planes'], [])

    def test_fuera_de_regla_cuenta_solo_su_zona(self):
        PoliticaFrecuencia.objects.create(tipo_equipo='rack', frecuencia=Frecuencia.SEMANAL)
        self.entrar(self.coord)
        self.assertEqual(self.ver('planning:planes').context['fuera_de_regla'], 1)
        self.entrar(self.jefe)
        self.assertEqual(self.ver('planning:planes').context['fuera_de_regla'], 2)

    def test_editar_plan_ajeno_404(self):
        self.entrar(self.coord)
        url = reverse('planning:plan_editar', args=[self.plan_b.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        r = self.client.post(url, {'frecuencia': 'semanal', 'fecha_inicio': self.manana, 'tecnico': self.tec_a.pk,
                                   'tolerancia_dias': 1, 'duracion_estimada_min': 10})  # sin «activo» = pausar
        self.assertEqual(r.status_code, 404)
        self.plan_b.refresh_from_db()
        self.assertTrue(self.plan_b.activo)
        self.assertEqual((self.plan_b.tecnico, self.plan_b.frecuencia), (self.tec_b, Frecuencia.MENSUAL))

    def test_selector_de_equipo_solo_su_zona(self):
        self.entrar(self.coord)
        for nombre in ('planning:plan_nuevo', 'planning:orden_puntual'):
            r = self.ver(nombre)
            self.assertContains(r, 'RACK-ALFA')
            self.assertNotContains(r, 'RACK-BRAVO')
            self.assertNotContains(r, 'PL-BRAVO')
            self.assertNotContains(r, 'RACK-NADIE')

    def test_crear_con_equipo_ajeno_falla(self):
        self.entrar(self.coord)
        rb2 = Rack.objects.create(id_qr='RACK-B2', tienda=self.tb, compresores_media=1)
        ordenes = OrdenPreventiva.objects.count()
        for equipo in (f'rack:{rb2.pk}', f'rack:{self.rn.pk}', f'planta:{self.pb.pk}'):
            r = self.client.post(reverse('planning:plan_nuevo'), {
                'equipo': equipo, 'frecuencia': 'mensual', 'fecha_inicio': self.manana, 'tecnico': self.tec_a.pk,
                'tolerancia_dias': 3, 'duracion_estimada_min': 60})
            self.assertIn('equipo', r.context['form'].errors)
            r = self.client.post(reverse('planning:orden_puntual'), {
                'equipo': equipo, 'fecha': self.manana, 'tecnico': self.tec_a.pk, 'tolerancia_dias': 3})
            self.assertIn('equipo', r.context['form'].errors)
        self.assertEqual(OrdenPreventiva.objects.count(), ordenes)
        self.assertFalse(rb2.planes.exists())

    def test_masiva_solo_su_zona(self):
        rb2 = Rack.objects.create(id_qr='RACK-B2', tienda=self.tb, compresores_media=1)
        self.entrar(self.coord)
        r = self.ver('planning:masiva')
        self.assertEqual(r.context['pendientes'], 1)  # PL-ALFA
        self.assertNotContains(r, 'Tienda Bravo')
        datos = {'tipo': 'todos', 'frecuencia': 'mensual', 'fecha_inicio': self.manana, 'dias_reparto': 1,
                 'tecnico': self.tec_a.pk, 'tolerancia_dias': 3}
        for extra in ({'zona': self.zb.pk}, {'tienda': self.tb.pk}, {'tienda': self.tn.pk}):
            r = self.client.post(reverse('planning:masiva'), {**datos, **extra})
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.context['form'].errors, extra)
        self.assertFalse(rb2.planes.exists())
        self.client.post(reverse('planning:masiva'), datos)
        self.assertTrue(self.pa.planes.exists())
        self.assertFalse(rb2.planes.exists())


class SelectorTecnicoTest(Base):
    def grupos(self, form):
        return [(titulo, [v for v, _ in opciones]) for titulo, opciones in list(form.fields['tecnico'].choices)[1:]]

    def test_orden_primero_la_zona_de_la_tienda(self):
        self.entrar(self.coord)
        r = self.ver('planning:orden', self.oa.pk)
        self.assertEqual(self.grupos(r.context['form_asignar']), [
            ('Magdalena (zona de la tienda)', [self.tec_a.pk]),
            ('Otras zonas', [self.tec_b.pk, self.tec_0.pk])])
        self.assertContains(r, 'Tadeo Prueba · Magdalena')
        self.assertContains(r, 'Ulises Prueba · Sur')

    def test_plan_existente_y_equipo_elegido(self):
        self.entrar(self.coord_b)
        r = self.ver('planning:plan_editar', self.plan_b.pk)
        self.assertEqual(self.grupos(r.context['form'])[0], ('Sur (zona de la tienda)', [self.tec_b.pk]))
        r = self.ver('planning:plan_nuevo', equipo=f'planta:{self.pb.pk}')
        self.assertEqual(self.grupos(r.context['form'])[0], ('Sur (zona de la tienda)', [self.tec_b.pk]))
        self.assertContains(r, f'data-zona="{self.zb.pk}"')

    def test_masiva_agrupa_por_zona(self):
        form = ProgramacionMasivaForm(usuario=User.objects.get(pk=self.coord_b.pk))
        self.assertEqual(self.grupos(form), [
            ('Sur', [self.tec_b.pk]), ('Magdalena', [self.tec_a.pk]), ('Sin zona', [self.tec_0.pk])])

    def test_todos_los_tecnicos_son_elegibles(self):
        form = OrdenPuntualForm({'equipo': f'rack:{self.ra.pk}', 'fecha': self.manana, 'tecnico': self.tec_b.pk,
                                 'tolerancia_dias': 3}, usuario=self.coord)
        self.assertTrue(form.is_valid(), form.errors)

    def test_la_zona_no_asigna_tecnico_solo(self):
        AsignacionTecnico.objects.create(tecnico=self.tec_b, tienda=self.ta, especialidad=Especialidad.PLANTAS)
        planes, _ = services.programacion_masiva(self.coord, [self.pa], Frecuencia.MENSUAL, self.manana)
        self.assertEqual((planes, self.pa.planes.get().tecnico), (1, self.tec_b))  # manda la asignación por tienda
        nueva = Rack.objects.create(id_qr='RACK-A2', tienda=self.ta, compresores_media=1)
        self.assertIsNone(services.tecnico_asignado(nueva))


class AvisoCargaTest(Base):
    def asignar(self, tecnico):
        return self.client.post(reverse('planning:orden', args=[self.oa.pk]),
                                {'accion': 'asignar', 'tecnico': tecnico.pk}, follow=True)

    def test_avisa_sin_detalle_y_no_bloquea(self):
        self.entrar(self.coord)
        r = self.asignar(self.tec_b)  # ese día tiene el rack y la planta de la zona B
        avisos = [m for m in self.mensajes(r) if 'ya tiene' in m]
        self.assertEqual(avisos, ['Ulises Prueba ya tiene 2 preventivos ese día.'])
        self.assertNotContains(r, self.ob.ticket)
        self.assertNotContains(r, 'Tienda Bravo')
        self.oa.refresh_from_db()
        self.assertEqual(self.oa.tecnico, self.tec_b)

    def test_sin_aviso_para_quien_ve_todo_o_sin_carga_externa(self):
        self.entrar(self.trans)
        self.assertFalse([m for m in self.mensajes(self.asignar(self.tec_b)) if 'ya tiene' in m])
        self.entrar(self.coord)
        nuevo = self.usuario('tec_libre', Rol.TECNICO, 'Zoe')
        self.assertFalse([m for m in self.mensajes(self.asignar(nuevo)) if 'ya tiene' in m])

    def test_aviso_en_puntual_plan_y_masiva(self):
        self.entrar(self.coord)
        r = self.client.post(reverse('planning:orden_puntual'), {
            'equipo': f'planta:{self.pa.pk}', 'fecha': self.manana, 'tecnico': self.tec_b.pk,
            'tolerancia_dias': 3}, follow=True)
        self.assertIn('Ulises Prueba ya tiene 2 preventivos ese día.', self.mensajes(r))
        r = self.client.post(reverse('planning:masiva'), {
            'tipo': 'plantas', 'frecuencia': 'mensual', 'fecha_inicio': self.manana, 'dias_reparto': 1,
            'tecnico': self.tec_b.pk, 'tolerancia_dias': 3}, follow=True)
        self.assertTrue([m for m in self.mensajes(r) if m.startswith('Ulises Prueba ya tiene')], self.mensajes(r))
        otra = Rack.objects.create(id_qr='RACK-A2', tienda=self.ta, compresores_media=1)
        r = self.client.post(reverse('planning:plan_nuevo'), {
            'equipo': f'rack:{otra.pk}', 'frecuencia': 'mensual', 'fecha_inicio': self.manana,
            'tecnico': self.tec_b.pk, 'tolerancia_dias': 3, 'duracion_estimada_min': 60}, follow=True)
        self.assertTrue([m for m in self.mensajes(r) if m.startswith('Ulises Prueba ya tiene')], self.mensajes(r))


class LineaYCumplimientoTest(Base):
    def test_linea_de_tiempo(self):
        services.definir_frecuencia('planta', Frecuencia.MENSUAL, self.jefe)
        self.entrar(self.coord)
        r = self.ver('planning:linea_tiempo')
        eventos = r.context['pagina'].object_list
        planes = {e.plan_id for e in eventos if e.plan_id}
        self.assertEqual(planes, {self.plan_a.pk})
        self.assertTrue(any(e.tipo == 'frecuencia_definida' for e in eventos))
        self.assertNotContains(r, self.ob.ticket)
        self.assertNotIn(self.coord_b, r.context['usuarios'])
        self.assertIn(self.coord, r.context['usuarios'])
        for params in ({'ticket': self.ob.ticket}, {'usuario': self.coord_b.pk}):
            self.assertEqual(self.ver('planning:linea_tiempo', **params).context['pagina'].paginator.count, 0)
        self.entrar(self.libre)
        self.assertContains(self.ver('planning:linea_tiempo'), self.ob.ticket)

    def test_cumplimiento(self):
        self.entrar(self.coord)
        r = self.ver('planning:cumplimiento', periodo='anio', mes=f'{self.manana:%Y-%m}')
        self.assertEqual([f['nombre'] for f in r.context['por_zona']], ['Magdalena'])
        self.assertEqual([f['nombre'] for f in r.context['por_tecnico']], ['Tadeo Prueba'])
        self.assertEqual(r.context['general']['total'], self.plan_a.ordenes.filter(
            fecha_programada__year=self.manana.year).count())
        self.assertEqual(sum(t['total'] for t in r.context['tendencia'] if t['mes'] > self.manana), 0)
        self.assertEqual([z.pk for z in r.context['zonas']], [self.za.pk])
        r = self.ver('planning:cumplimiento', zona=self.zb.pk, mes=f'{self.manana:%Y-%m}')
        self.assertEqual(r.context['general']['total'], 0)


class ReportesTest(Base):
    def test_dashboard(self):
        self.entrar(self.coord)
        r = self.ver('analytics:dashboard', fecha_inicio=timezone.localdate(),
                     fecha_fin=self.manana + timedelta(days=60))
        self.assertEqual(r.context['visitas_conteo'], 1)
        self.assertEqual([h.pk for h in r.context['historial']], [self.reg_a.pk])
        self.assertEqual([t.pk for t in r.context['tiendas']], [self.ta.pk])
        self.assertEqual([f['nombre'] for f in r.context['cobertura_por_zona']], ['Magdalena'])
        self.assertEqual([str(f['nombre']) for f in r.context['cobertura_por_tecnico']], ['Tadeo Prueba'])
        self.assertEqual(r.context['cobertura_global']['plantas']['programados'], 0)
        self.assertNotContains(r, 'RACK-BRAVO')
        # Una tienda de otra zona se ignora: queda «Todas» y nada ajeno.
        r = self.ver('analytics:dashboard', tienda=self.tb.pk)
        self.assertEqual((r.context['tienda_seleccionada'], [h.pk for h in r.context['historial']]),
                         ('', [self.reg_a.pk]))
        self.assertNotContains(r, 'Tienda Bravo')

    def test_csv(self):
        self.entrar(self.coord)
        for params in ({}, {'tienda': self.tb.pk}, {'tipo_activo': 'plantas'}):
            csv = b''.join(self.ver('analytics:exportar', **params).streaming_content).decode()
            self.assertNotIn('BRAVO', csv.upper(), params)
        self.entrar(self.jefe)
        csv = b''.join(self.ver('analytics:exportar').streaming_content).decode()
        for texto in ('RACK-ALFA', 'RACK-BRAVO', 'PL-BRAVO'):
            self.assertIn(texto, csv)

    def urls_b(self):
        return [reverse('operations:pdf_rack', args=[self.reg_b.pk]),
                reverse('operations:pdf_planta', args=[self.regp_b.pk]),
                reverse('operations:foto', args=[self.foto_b.pk]),
                reverse('operations:foto', args=[self.foto_pb.pk])]

    def test_pdf_y_fotos(self):
        self.entrar(self.coord)
        for url in self.urls_b():
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertEqual(self.ver('operations:pdf_rack', self.reg_a.pk).status_code, 200)
        self.assertEqual(self.ver('operations:foto', self.foto_a.pk).status_code, 200)
        for usuario in (self.libre, self.trans, self.jefe, self.coord_b, self.tec_b):
            self.entrar(usuario)
            for url in self.urls_b():
                self.assertEqual(self.client.get(url).status_code, 200, (usuario.username, url))


class InventarioTest(Base):
    def setUp(self):
        Marca.objects.get_or_create(nombre='COPELAND', defaults={'tipo_equipo': 'ambos'})
        Compresor.objects.get_or_create(rack=self.rb, numero=1, defaults={'temperatura': 'media', 'serie': 'COMP-B'})

    def rack(self, **kw):
        datos = {'tipo': 'rack', 'tienda': self.ta.pk, 'id_qr': 'NUEVO-1', 'marca': 'COPELAND', 'modelo': 'M1',
                 'refigerante': 'R-404A', 'compresores_media': 1, 'compresores_baja': 0}
        datos.update(kw)
        return self.client.post(reverse('inventory:registrar'), datos)

    def sin_datos_de_bravo(self, resp):
        for texto in ('Tienda Bravo', 'RACK-BRAVO'):
            self.assertNotContains(resp, texto)
        self.assertContains(resp, 'ya está registrado en otra zona')

    def test_listado(self):
        self.entrar(self.coord)
        r = self.ver('inventory:equipos')
        self.assertEqual({e.id_qr for e in r.context['pagina']}, {'RACK-ALFA', 'PL-ALFA'})
        self.assertEqual(list(r.context['tiendas']), [self.ta])
        for params in ({'tienda': self.tb.pk}, {'q': 'BRAVO'}):
            self.assertEqual(list(self.ver('inventory:equipos', **params).context['pagina']), [])
        self.entrar(self.tec_a)
        self.assertEqual(len(self.ver('inventory:equipos').context['pagina']), 5)

    def test_registrar_en_tienda_ajena_falla(self):
        self.entrar(self.coord)
        self.assertNotContains(self.ver('inventory:registrar', tipo='rack'), 'Tienda Bravo')
        for tienda in (self.tb, self.tn):
            r = self.rack(tienda=tienda.pk)
            self.assertIn('tienda', r.context['form'].errors)
        self.assertFalse(Rack.objects.filter(id_qr='NUEVO-1').exists())
        self.assertEqual(self.rack().status_code, 302)

    def test_duplicados_de_otra_zona_se_detectan_sin_revelar_datos(self):
        self.entrar(self.coord)
        for datos in ({'id_qr': 'rack bravo'}, {'serie': 'ser bravo'}, {'comp-1-serie': 'comp-b'}):
            self.sin_datos_de_bravo(self.rack(**datos))
        self.sin_datos_de_bravo(self.client.post(reverse('inventory:registrar'), {
            'tipo': 'unidad', 'tienda': self.ta.pk, 'id_qr': 'NUEVA-U', 'marca': 'COPELAND', 'modelo': 'M1',
            'refigerante': 'R-404A', 'temperatura': 'media', 'compresor_modelo': 'C1', 'compresor_serie': 'comp-b'}))
        self.assertFalse(Rack.objects.filter(id_qr__startswith='NUEV').exists())

    def test_verificar_codigo(self):
        self.entrar(self.coord)
        r = self.ver('inventory:verificar_codigo', id_qr='rack-bravo').json()
        self.assertEqual((r['disponible'], r['mensaje']), (False, 'Ya está registrado en otra zona'))
        self.assertIn('Tienda Alfa', self.ver('inventory:verificar_codigo', id_qr='rack-alfa').json()['mensaje'])
        for usuario in (self.libre, self.jefe, self.tec_a):
            self.entrar(usuario)
            self.assertIn('Tienda Bravo',
                          self.ver('inventory:verificar_codigo', id_qr='rack-bravo').json()['mensaje'])

    def test_marcas_cuenta_solo_sus_equipos(self):
        self.entrar(self.coord)
        marcas = {m.nombre: m.equipos for m in self.ver('inventory:marcas').context['marcas']}
        self.assertEqual(marcas['COPELAND'], 0)


@override_settings(TRANSPORTES_ACTIVO=True)
class TransportesZonaTest(Base):
    def parada(self, tienda, hora, secuencia=1, usuario=None):
        return Transporte.objects.create(usuario=usuario or self.tec_b, tipo=TipoRegistro.PARADA,
                                         fecha=timezone.localdate(), hora=hora, tienda=tienda, secuencia=secuencia,
                                         valor_reportado=5000 if secuencia > 1 else 0)

    def test_bandeja_y_revision(self):
        en_a, en_b = self.parada(self.ta, '08:00'), self.parada(self.tb, '09:00', 2)
        self.entrar(self.coord)
        r = self.ver('transportes:bandeja')
        self.assertEqual([t.pk for t in r.context['registros']], [en_a.pk])
        self.assertEqual(r.context['pendientes'], 1)
        url = reverse('transportes:detalle', args=[en_b.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, {'accion': 'aprobar'}).status_code, 404)
        en_b.refresh_from_db()
        self.assertEqual(en_b.estado, Estado.PENDIENTE)
        r = self.ver('transportes:detalle', en_a.pk)
        self.assertContains(r, 'Parada en otra zona')
        self.assertNotContains(r, 'Tienda Bravo')
        self.entrar(self.libre)
        self.assertEqual(len(self.ver('transportes:bandeja').context['registros']), 2)

    def test_vale_solo_en_sus_tiendas_y_con_tickets_de_su_zona(self):
        self.entrar(self.coord)
        datos = {'fecha': timezone.localdate(), 'tienda': self.ta.pk, 'valor': 1000, 'motivo': 'Visita'}
        self.assertNotContains(self.ver('transportes:registrar'), 'Tienda Bravo')
        for extra in ({'tienda': self.tb.pk}, {'tipo_ticket': 'MP-T', 'numero_ticket': self.ob.ticket}):
            r = self.client.post(reverse('transportes:registrar'), {**datos, **extra})
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.context['form'].errors)
        self.assertEqual(Transporte.objects.count(), 0)
        r = self.client.post(reverse('transportes:registrar'),
                             {**datos, 'tipo_ticket': 'MP-T', 'numero_ticket': self.oa.ticket})
        self.assertEqual(r.status_code, 302)

    def test_tecnico_registra_en_cualquier_zona(self):
        self.entrar(self.tec_a)
        self.assertContains(self.ver('transportes:registrar'), 'Tienda Bravo')


class TecnicoSinLimiteTest(Base):
    def test_inicia_y_ejecuta_en_otra_zona(self):
        self.entrar(self.tec_a)
        self.assertContains(self.ver('operations:scanner'), 'RACK-BRAVO')
        self.assertTrue(self.ver('operations:api_rack_qr', 'RACK-BRAVO').json()['ok'])
        self.assertTrue(self.ver('operations:api_planta_qr', 'PL-BRAVO').json()['ok'])
        self.assertEqual(self.ver('operations:ficha', self.rb.pk).status_code, 200)
        r = self.client.post(reverse('operations:iniciar', args=[self.rb.pk]), {'tipo_actividad': 'preventivo'})
        registro = RegistroActividad.objects.get(tecnico=self.tec_a, cerrado=False)
        self.assertRedirects(r, reverse('operations:checkin', args=[registro.pk]))
        self.assertEqual(OrdenPreventiva.objects.get(registro_rack=registro).estado, EstadoOrden.EN_EJECUCION)
        self.assertEqual(self.ver('operations:checkout', registro.pk).status_code, 200)

    def test_agenda_completa_y_sus_reportes(self):
        ajena = services.crear_orden_puntual(self.pb, timezone.localdate(), self.coord_b, tecnico=self.tec_a)
        visita_b = self.visita(self.rb, self.tec_a)
        self.entrar(self.tec_a)
        r = self.ver('planning:mi_agenda')
        self.assertContains(r, ajena.ticket)
        self.assertContains(r, self.oa.ticket)
        self.assertEqual(self.ver('operations:pdf_rack', visita_b.pk).status_code, 200)


class PantallaZonasTest(Base):
    def post(self, **datos):
        return self.client.post(reverse('inventory:zonas'), datos)

    def zonas_de(self, usuario):
        return set(usuario.zonas.values_list('pk', flat=True))

    def test_sin_acceso_tecnico_y_planeacion(self):
        for usuario in (self.tec_a, self.plan_u):
            self.entrar(usuario)
            self.assertEqual(self.ver('inventory:zonas').status_code, 302)
            self.assertEqual(self.post(accion='crear_zona', nombre='Hack').status_code, 302)
            self.assertEqual(self.post(accion='tecnico', usuario=self.tec_a.pk, zona=self.zb.pk).status_code, 302)
        self.assertEqual(Zona.objects.count(), 2)
        self.assertEqual(self.zonas_de(self.tec_a), {self.za.pk})

    def test_menu(self):
        self.entrar(self.coord)
        self.assertContains(self.ver('planning:calendario'), reverse('inventory:zonas'))
        self.entrar(self.tec_a)
        self.assertNotContains(self.ver('operations:scanner'), reverse('inventory:zonas'))

    def test_jefe_y_transversal_administran(self):
        for usuario, nombre in ((self.jefe, 'Norte'), (self.trans, 'Cedi')):
            self.entrar(usuario)
            r = self.ver('inventory:zonas')
            self.assertContains(r, 'Sin zona: ve todas')
            self.assertEqual({z.nombre: z.n_tiendas for z in r.context['zonas']}['Magdalena'], 1)
            self.post(accion='crear_zona', nombre=nombre)
            zona = Zona.objects.get(nombre=nombre)
            self.post(accion='coordinador', usuario=self.libre.pk, zonas=[self.za.pk, zona.pk])
            self.assertEqual(self.zonas_de(self.libre), {self.za.pk, zona.pk})
            self.post(accion='coordinador', usuario=self.libre.pk)
            self.assertEqual(self.zonas_de(self.libre), set())
            self.post(accion='tecnico', usuario=self.tec_b.pk, zona=zona.pk)
            self.assertEqual(self.zonas_de(self.tec_b), {zona.pk})
            self.post(accion='tecnico', usuario=self.tec_b.pk, zona='')
            self.assertEqual(self.zonas_de(self.tec_b), set())
        self.post(accion='crear_zona', nombre='  magdaléna ')
        self.assertEqual(Zona.objects.count(), 4)

    def test_coordinador_limitado_ve_solo_lo_suyo(self):
        self.entrar(self.coord)
        r = self.ver('inventory:zonas')
        self.assertEqual([z.pk for z in r.context['zonas']], [self.za.pk])
        self.assertEqual({t.pk for t in r.context['tecnicos_editables']}, {self.tec_a.pk, self.tec_0.pk})
        self.assertNotContains(r, 'Ulises')
        self.assertNotContains(r, 'Tienda Nadie')
        self.assertNotContains(r, 'value="coordinador"')
        self.assertNotContains(r, 'value="tiendas_previa"')

    def test_coordinador_mueve_tecnicos_solo_en_su_zona(self):
        self.entrar(self.coord)
        self.post(accion='tecnico', usuario=self.tec_0.pk, zona=self.za.pk)
        self.assertEqual(self.zonas_de(self.tec_0), {self.za.pk})
        self.post(accion='tecnico', usuario=self.tec_0.pk, zona='')
        self.assertEqual(self.zonas_de(self.tec_0), set())
        self.assertEqual(self.post(accion='tecnico', usuario=self.tec_0.pk, zona=self.zb.pk).status_code, 403)
        for zona in (self.za.pk, ''):
            self.assertEqual(self.post(accion='tecnico', usuario=self.tec_b.pk, zona=zona).status_code, 403)
        self.assertEqual(self.zonas_de(self.tec_0), set())
        self.assertEqual(self.zonas_de(self.tec_b), {self.zb.pk})
        # Un técnico que además es de otra zona tampoco es suyo.
        self.tec_a.zonas.add(self.zb)
        self.assertEqual(self.post(accion='tecnico', usuario=self.tec_a.pk, zona=self.za.pk).status_code, 403)
        self.assertEqual(self.zonas_de(self.tec_a), {self.za.pk, self.zb.pk})

    def test_coordinador_no_escala(self):
        intentos = [
            {'accion': 'coordinador', 'usuario': self.coord.pk, 'zonas': [self.za.pk, self.zb.pk]},
            {'accion': 'coordinador', 'usuario': self.coord.pk},
            {'accion': 'coordinador', 'usuario': self.coord_b.pk, 'zonas': [self.za.pk]},
            {'accion': 'crear_zona', 'nombre': 'Hack'},
            {'accion': 'tiendas_previa', 'zona': self.za.pk, 'lista': 'B1'},
            {'accion': 'tiendas_guardar', 'zona': self.za.pk, 'lista': 'B1'},
        ]
        for coordinador in (self.coord, self.libre):
            self.entrar(coordinador)
            for datos in intentos:
                self.assertEqual(self.post(**datos).status_code, 403, datos)
            # El formulario de técnicos no sirve para cambiar a un coordinador.
            self.assertEqual(self.post(accion='tecnico', usuario=self.coord.pk, zona='').status_code, 404)
        self.assertEqual(self.zonas_de(self.coord), {self.za.pk})
        self.assertEqual(self.zonas_de(self.coord_b), {self.zb.pk})
        self.tb.refresh_from_db()
        self.assertEqual((self.tb.zona, Zona.objects.count()), (self.zb, 2))

    def test_coordinador_sin_zona_solo_consulta(self):
        self.entrar(self.libre)
        r = self.ver('inventory:zonas')
        self.assertEqual(len(r.context['zonas']), 2)
        self.assertEqual(r.context['tecnicos_editables'], [])
        self.assertContains(r, 'No tienes zona asignada')
        for zona in (self.za.pk, ''):
            self.assertEqual(self.post(accion='tecnico', usuario=self.tec_0.pk, zona=zona).status_code, 403)

    def test_pegar_tiendas(self):
        Tienda.objects.create(nombre='Olímpica Río', codigo='R1')
        Tienda.objects.create(nombre='Gemela', codigo='G1')
        Tienda.objects.create(nombre='GEMELA ', codigo='G2')
        lista = 'b-1\n olimpica rio \nn1\nN1\n\nGemela\nNo existe\n---\na1\n'
        self.entrar(self.jefe)
        r = self.post(accion='tiendas_previa', zona=self.za.pk, lista=lista)
        previa = r.context['previa']
        self.assertEqual({t.codigo for t in previa['encontradas']}, {'B1', 'R1', 'N1', 'A1'})
        self.assertEqual(previa['no_encontradas'], ['No existe', '---'])
        self.assertEqual([a['linea'] for a in previa['ambiguas']], ['Gemela'])
        self.assertEqual([t.codigo for t in previa['cambian']], ['B1'])
        self.assertContains(r, 'Tienda Bravo: Sur → Magdalena')
        self.assertFalse(Tienda.objects.filter(codigo='R1', zona__isnull=False).exists())  # la vista previa no guarda
        r = self.post(accion='tiendas_guardar', zona=self.za.pk, lista=lista)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(set(Tienda.objects.filter(zona=self.za).values_list('codigo', flat=True)),
                         {'A1', 'B1', 'R1', 'N1'})
        self.assertIn('3 tienda(s) asignada(s) a Magdalena. 3 línea(s) sin asignar.', self.mensajes(r))

    def test_entradas_invalidas(self):
        self.entrar(self.jefe)
        self.assertEqual(self.post(accion='tiendas_guardar', zona='abc', lista='A1').status_code, 404)
        self.assertEqual(self.post(accion='tiendas_guardar', zona=self.za.pk, lista=' ').status_code, 302)
        self.assertEqual(self.post(accion='coordinador', usuario=self.trans.pk).status_code, 404)
        self.assertEqual(self.post(accion='tecnico', usuario=self.tec_a.pk, zona='999999').status_code, 404)


class AdminZonasTest(Base):
    def test_admin_de_usuarios(self):
        admin = User.objects.create_superuser(username='adm', password='x', first_name='Ada')
        self.client.force_login(admin)
        r = self.client.get(reverse('admin:users_tecnico_change', args=[self.coord.pk]))
        self.assertContains(r, 'name="zonas"')
        r = self.client.get(reverse('admin:users_tecnico_changelist'), {'zonas__id__exact': self.zb.pk})
        self.assertEqual({u.pk for u in r.context['cl'].result_list}, {self.coord_b.pk, self.tec_b.pk})
