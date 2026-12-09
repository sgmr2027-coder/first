from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from inventory.models import AsignacionTecnico, Especialidad, PlantaElectrica, Rack, RegistroPlanta, Tienda
from operations.models import RegistroActividad, TipoActividad
from users.models import Rol

from . import services
from .models import EstadoOrden, Frecuencia, OrdenPreventiva, PlanMantenimiento

User = get_user_model()


class Base(TestCase):
    def setUp(self):
        self.tienda = Tienda.objects.create(nombre='Tienda Centro', codigo='T1')
        self.rack = Rack.objects.create(id_qr='RACK-1', tienda=self.tienda, compresores_media=1)
        self.planta = PlantaElectrica.objects.create(id_qr='PL-1', tienda=self.tienda)
        self.tecnico = User.objects.create_user(username='tec', password='x', rol=Rol.TECNICO)
        self.otro = User.objects.create_user(username='tec2', password='x', rol=Rol.TECNICO)
        self.supervisor = User.objects.create_user(username='sup', password='x', rol=Rol.SUPERVISOR)

    def plan(self, **kw):
        datos = dict(rack=self.rack, frecuencia=Frecuencia.MENSUAL, fecha_inicio=date(2027, 1, 4),
                     evitar_domingos=False, tolerancia_dias=3)
        datos.update(kw)
        return PlanMantenimiento.objects.create(**datos)


class FechasTest(Base):
    def test_mensual_fin_de_mes_no_acumula_desfase(self):
        plan = self.plan(fecha_inicio=date(2027, 1, 31))
        fechas = [services.fecha_ocurrencia(plan, n) for n in range(4)]
        self.assertEqual(fechas, [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)])

    def test_semanal_y_trimestral(self):
        semanal = self.plan(frecuencia=Frecuencia.SEMANAL)
        self.assertEqual(services.fecha_ocurrencia(semanal, 2), date(2027, 1, 18))
        trimestral = self.plan(frecuencia=Frecuencia.TRIMESTRAL, rack=None, planta=self.planta)
        self.assertEqual(services.fecha_ocurrencia(trimestral, 1), date(2027, 4, 4))

    def test_domingo_pasa_a_lunes(self):
        plan = self.plan(fecha_inicio=date(2027, 1, 3), evitar_domingos=True)  # domingo
        self.assertEqual(services.fecha_ocurrencia(plan, 0), date(2027, 1, 4))


class GeneracionTest(Base):
    def test_genera_horizonte_e_idempotente(self):
        self.plan()
        hoy = date(2027, 1, 1)
        creadas = services.generar_ordenes(dias=90, hoy=hoy)
        self.assertEqual(creadas, 3)  # 4 ene, 4 feb, 4 mar
        self.assertEqual(services.generar_ordenes(dias=90, hoy=hoy), 0)
        self.assertEqual(OrdenPreventiva.objects.count(), 3)
        o = OrdenPreventiva.objects.first()
        self.assertEqual(o.fecha_limite, date(2027, 1, 7))
        self.assertEqual(o.tienda, self.tienda)

    def test_no_rellena_pasado(self):
        self.plan(fecha_inicio=date(2026, 1, 4))
        services.generar_ordenes(dias=40, hoy=date(2027, 1, 10))
        fechas = list(OrdenPreventiva.objects.values_list('fecha_programada', flat=True))
        self.assertEqual(fechas, [date(2027, 2, 4)])

    def test_continua_despues_de_la_ultima(self):
        self.plan()
        services.generar_ordenes(dias=40, hoy=date(2027, 1, 1))
        services.generar_ordenes(dias=40, hoy=date(2027, 2, 1))
        self.assertEqual(OrdenPreventiva.objects.count(), 3)

    def test_asigna_tecnico_de_la_tienda(self):
        AsignacionTecnico.objects.create(tecnico=self.tecnico, tienda=self.tienda, especialidad=Especialidad.RACKS)
        AsignacionTecnico.objects.create(tecnico=self.otro, tienda=self.tienda, especialidad=Especialidad.PLANTAS)
        self.plan()
        self.plan(rack=None, planta=self.planta)
        services.generar_ordenes(dias=10, hoy=date(2027, 1, 1))
        self.assertEqual(OrdenPreventiva.objects.get(rack=self.rack).tecnico, self.tecnico)
        self.assertEqual(OrdenPreventiva.objects.get(planta=self.planta).tecnico, self.otro)

    def test_plan_inactivo_no_genera(self):
        self.plan(activo=False)
        self.assertEqual(services.generar_ordenes(dias=90, hoy=date(2027, 1, 1)), 0)

    def test_replanificar_cambio_de_frecuencia(self):
        plan = self.plan(frecuencia=Frecuencia.SEMANAL)
        hoy = date(2027, 1, 1)
        services.generar_ordenes(dias=30, hoy=hoy)
        self.assertEqual(plan.ordenes.count(), 4)
        plan.frecuencia = Frecuencia.MENSUAL
        plan.save()
        services.replanificar(plan, dias=30, hoy=hoy)
        vigentes = plan.ordenes.filter(reemplazada=False)
        self.assertEqual(list(vigentes.values_list('fecha_programada', flat=True)), [date(2027, 1, 4)])
        # Las reemplazadas NO se borran: su ticket queda trazable como cancelado.
        self.assertEqual(plan.ordenes.filter(reemplazada=True, estado=EstadoOrden.CANCELADA).count(), 4)
        self.assertEqual(vigentes.get().ticket, 'MP-T000005')

    def test_programacion_masiva_reparte_por_tienda(self):
        tienda2 = Tienda.objects.create(nombre='Tienda Norte', codigo='T2')
        Rack.objects.create(id_qr='RACK-2', tienda=tienda2)
        equipos = services.equipos_sin_plan()
        self.assertEqual(len(equipos), 3)
        planes, _ = services.programacion_masiva(self.supervisor, equipos, Frecuencia.MENSUAL, date(2027, 1, 4))
        self.assertEqual(planes, 3)
        fechas = {p.equipo.id_qr: p.fecha_inicio for p in PlanMantenimiento.objects.all()}
        self.assertEqual(fechas['RACK-1'], fechas['PL-1'])        # misma tienda → mismo día
        self.assertNotEqual(fechas['RACK-1'], fechas['RACK-2'])   # otra tienda → otro día
        self.assertTrue(all(p.creado_por == self.supervisor for p in PlanMantenimiento.objects.all()))
        self.assertEqual(services.equipos_sin_plan(), [])


class TicketTest(Base):
    def test_consecutivo_mp_t_en_orden_cronologico(self):
        self.plan()
        services.generar_ordenes(dias=90, hoy=date(2027, 1, 1))
        tickets = list(OrdenPreventiva.objects.order_by('fecha_programada').values_list('ticket', flat=True))
        self.assertEqual(tickets, ['MP-T000001', 'MP-T000002', 'MP-T000003'])

    def test_puntual_continua_el_consecutivo_y_asigna_tecnico(self):
        AsignacionTecnico.objects.create(tecnico=self.tecnico, tienda=self.tienda, especialidad=Especialidad.PLANTAS)
        self.plan()
        services.generar_ordenes(dias=10, hoy=date(2027, 1, 1))
        orden = services.crear_orden_puntual(self.planta, date(2027, 2, 10), self.supervisor, notas='Temporada')
        self.assertEqual(orden.ticket, 'MP-T000002')
        self.assertIsNone(orden.plan)
        self.assertEqual(orden.tecnico, self.tecnico)
        self.assertEqual(orden.programada_por, self.supervisor)
        self.assertEqual(orden.fecha_limite, date(2027, 2, 13))


class EstadosYMetricasTest(Base):
    def test_vencida_y_metricas(self):
        plan = self.plan()
        services.generar_ordenes(dias=40, hoy=date(2027, 1, 1))
        o1, o2 = OrdenPreventiva.objects.order_by('fecha_programada')
        hoy = date(2027, 1, 20)
        self.assertTrue(o1.esta_vencida(hoy))
        self.assertFalse(o2.esta_vencida(hoy))
        self.assertEqual(OrdenPreventiva.objects.vencidas(hoy).count(), 1)
        m = services.metricas(OrdenPreventiva.objects.all(), hoy=hoy)
        self.assertEqual((m['total'], m['vencidas'], m['pendientes'], m['cumplimiento']), (2, 1, 1, 0.0))

    def test_reprogramar_y_cancelar(self):
        self.plan()
        services.generar_ordenes(dias=10, hoy=date(2027, 1, 1))
        o = OrdenPreventiva.objects.get()
        with self.assertRaises(ValueError):
            services.reprogramar(o, date(2027, 1, 10), '')
        services.reprogramar(o, date(2027, 1, 10), 'Tienda en inventario', self.supervisor)
        o.refresh_from_db()
        self.assertEqual((o.fecha_programada, o.fecha_limite, o.veces_reprogramada), (date(2027, 1, 10), date(2027, 1, 13), 1))
        self.assertIn('Tienda en inventario', o.notas)
        services.cancelar(o, 'Equipo dado de baja', self.supervisor)
        self.assertEqual(o.estado, EstadoOrden.CANCELADA)
        with self.assertRaises(ValueError):
            services.reprogramar(o, date(2027, 1, 12), 'otra')


class VinculacionCampoTest(Base):
    """El flujo real del técnico (iniciar → cierre) completa la orden programada."""

    def setUp(self):
        super().setUp()
        self.plan()
        hoy = timezone.localdate()
        PlanMantenimiento.objects.update(fecha_inicio=hoy)
        services.generar_ordenes(dias=5, hoy=hoy)
        self.client.login(username='tec', password='x')

    def test_preventivo_rack_completa_orden(self):
        self.client.post(reverse('operations:iniciar', args=[self.rack.pk]), {'tipo_actividad': TipoActividad.PREVENTIVO})
        orden = OrdenPreventiva.objects.get(rack=self.rack)
        self.assertEqual(orden.estado, EstadoOrden.EN_EJECUCION)
        registro = RegistroActividad.objects.get()
        self.assertEqual(orden.registro_rack, registro)

        self.client.post(reverse('operations:checkout', args=[registro.pk]), {'observaciones': 'ok'})
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrden.COMPLETADA)
        self.assertTrue(orden.a_tiempo)

    def test_correctivo_no_toca_la_orden(self):
        self.client.post(reverse('operations:iniciar', args=[self.rack.pk]), {'tipo_actividad': TipoActividad.CORRECTIVO})
        self.assertEqual(OrdenPreventiva.objects.get(rack=self.rack).estado, EstadoOrden.PROGRAMADA)

    def test_revision_planta_completa_orden_y_no_duplica_registro(self):
        PlanMantenimiento.objects.create(planta=self.planta, fecha_inicio=timezone.localdate(), evitar_domingos=False)
        services.generar_ordenes(dias=5)
        url = reverse('operations:iniciar_planta', args=[self.planta.pk])
        self.client.post(url)
        self.client.post(url)  # doble clic
        self.assertEqual(RegistroPlanta.objects.count(), 1)
        registro = RegistroPlanta.objects.get()
        self.client.post(reverse('operations:revision_planta', args=[registro.pk]), {'observaciones': 'ok'})
        orden = OrdenPreventiva.objects.get(planta=self.planta)
        self.assertEqual(orden.estado, EstadoOrden.COMPLETADA)


class ProgramacionSupervisorVistasTest(Base):
    def test_tecnico_no_puede_programar(self):
        self.client.login(username='tec', password='x')
        for nombre in ('planning:planes', 'planning:plan_nuevo', 'planning:masiva', 'planning:orden_puntual'):
            resp = self.client.get(reverse(nombre))
            self.assertRedirects(resp, reverse('operations:scanner'), fetch_redirect_response=False)
        resp = self.client.post(reverse('planning:orden_puntual'), {'equipo': f'rack:{self.rack.pk}'})
        self.assertEqual(OrdenPreventiva.objects.count(), 0)

    def test_supervisor_crea_plan_desde_pantalla(self):
        self.client.login(username='sup', password='x')
        hoy = timezone.localdate()
        resp = self.client.post(reverse('planning:plan_nuevo'), {
            'equipo': f'rack:{self.rack.pk}', 'frecuencia': Frecuencia.MENSUAL, 'fecha_inicio': hoy.isoformat(),
            'tolerancia_dias': 3, 'duracion_estimada_min': 60, 'evitar_domingos': '',
        })
        self.assertRedirects(resp, reverse('planning:planes'), fetch_redirect_response=False)
        plan = PlanMantenimiento.objects.get()
        self.assertEqual(plan.creado_por, self.supervisor)
        self.assertTrue(plan.ordenes.filter(ticket='MP-T000001', programada_por=self.supervisor).exists())
        # No permite un segundo plan activo para el mismo equipo.
        resp = self.client.post(reverse('planning:plan_nuevo'), {
            'equipo': f'rack:{self.rack.pk}', 'frecuencia': Frecuencia.MENSUAL, 'fecha_inicio': hoy.isoformat(),
            'tolerancia_dias': 3, 'duracion_estimada_min': 60,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(PlanMantenimiento.objects.count(), 1)

    def test_editar_plan_replanifica(self):
        self.client.login(username='sup', password='x')
        hoy = timezone.localdate()
        plan, _ = services.crear_plan(self.rack, self.supervisor, frecuencia=Frecuencia.SEMANAL,
                                      fecha_inicio=hoy, evitar_domingos=False)
        antes = plan.ordenes.count()
        resp = self.client.post(reverse('planning:plan_editar', args=[plan.pk]), {
            'frecuencia': Frecuencia.MENSUAL, 'fecha_inicio': hoy.isoformat(), 'tolerancia_dias': 3,
            'duracion_estimada_min': 60, 'activo': 'on',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertLess(plan.ordenes.filter(reemplazada=False, fecha_programada__gt=hoy).count(), antes)

    def test_masiva_desde_pantalla(self):
        self.client.login(username='sup', password='x')
        resp = self.client.post(reverse('planning:masiva'), {
            'tipo': 'racks', 'frecuencia': Frecuencia.TRIMESTRAL, 'fecha_inicio': timezone.localdate().isoformat(),
            'dias_reparto': 10, 'tolerancia_dias': 2,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(PlanMantenimiento.objects.filter(rack=self.rack, frecuencia=Frecuencia.TRIMESTRAL).count(), 1)
        self.assertFalse(PlanMantenimiento.objects.filter(planta=self.planta).exists())

    def test_puntual_desde_calendario_y_busqueda_ticket(self):
        self.client.login(username='sup', password='x')
        manana = timezone.localdate() + timedelta(days=1)
        resp = self.client.get(reverse('planning:orden_puntual'), {'fecha': manana.isoformat()})
        self.assertEqual(resp.context['form'].initial['fecha'], manana)
        resp = self.client.post(reverse('planning:orden_puntual'), {
            'equipo': f'planta:{self.planta.pk}', 'fecha': manana.isoformat(), 'tolerancia_dias': 3,
        })
        orden = OrdenPreventiva.objects.get()
        self.assertRedirects(resp, reverse('planning:orden', args=[orden.pk]), fetch_redirect_response=False)
        # Buscar por ticket completo o solo el número
        for q in ('MP-T000001', 'mp-t000001', '1'):
            resp = self.client.get(reverse('planning:calendario'), {'ticket': q})
            self.assertRedirects(resp, reverse('planning:orden', args=[orden.pk]), fetch_redirect_response=False)

    def test_puntual_no_permite_fecha_pasada(self):
        self.client.login(username='sup', password='x')
        ayer = timezone.localdate() - timedelta(days=1)
        resp = self.client.post(reverse('planning:orden_puntual'), {
            'equipo': f'rack:{self.rack.pk}', 'fecha': ayer.isoformat(), 'tolerancia_dias': 3,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(OrdenPreventiva.objects.exists())


class VistasTest(Base):
    def setUp(self):
        super().setUp()
        self.plan(tecnico=self.tecnico, fecha_inicio=timezone.localdate())
        services.generar_ordenes(dias=40)
        self.orden = OrdenPreventiva.objects.order_by('fecha_programada').first()

    def test_calendario_solo_supervisor(self):
        self.client.login(username='tec', password='x')
        self.assertRedirects(self.client.get(reverse('planning:calendario')), reverse('operations:scanner'),
                             fetch_redirect_response=False)
        self.client.login(username='sup', password='x')
        resp = self.client.get(reverse('planning:calendario'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Tienda Centro')
        self.assertGreaterEqual(resp.context['kpis']['total'], 1)

    def test_calendario_mes_invalido_y_filtros(self):
        self.client.login(username='sup', password='x')
        resp = self.client.get(reverse('planning:calendario'), {'mes': 'basura', 'tipo': 'plantas', 'tecnico': 'sin'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['kpis']['total'], 0)

    def test_reprogramar_desde_detalle(self):
        self.client.login(username='sup', password='x')
        nueva = self.orden.fecha_programada + timedelta(days=2)
        resp = self.client.post(reverse('planning:orden', args=[self.orden.pk]),
                                {'accion': 'reprogramar', 'fecha': nueva.isoformat(), 'motivo': 'Lluvia'})
        self.assertEqual(resp.status_code, 302)
        self.orden.refresh_from_db()
        self.assertEqual(self.orden.fecha_programada, nueva)

    def test_generar_desde_calendario(self):
        self.client.login(username='sup', password='x')
        resp = self.client.post(reverse('planning:generar'), {'next': 'https://evil.example'})
        self.assertRedirects(resp, reverse('planning:calendario'), fetch_redirect_response=False)

    def test_mi_agenda_tecnico(self):
        self.client.login(username='tec', password='x')
        resp = self.client.get(reverse('planning:mi_agenda'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'RACK-1')


class SeguridadReportesTest(Base):
    def setUp(self):
        super().setUp()
        self.registro = RegistroActividad.objects.create(
            rack=self.rack, tecnico=self.tecnico, tipo_actividad=TipoActividad.PREVENTIVO,
            hora_inicio=timezone.now(), hora_fin=timezone.now(), cerrado=True,
        )
        self.url = reverse('operations:pdf_rack', args=[self.registro.pk])

    def test_pdf_requiere_login(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_pdf_de_otro_tecnico_prohibido(self):
        self.client.login(username='tec2', password='x')
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_pdf_propio_y_supervisor_ok(self):
        self.client.login(username='tec', password='x')
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.client.login(username='sup', password='x')
        self.assertEqual(self.client.get(self.url).status_code, 200)
