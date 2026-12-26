from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from inventory.models import AsignacionTecnico, Especialidad, PlantaElectrica, Rack, RegistroPlanta, Tienda, Zona
from operations.models import RegistroActividad, TipoActividad
from users.models import Rol
from operations.pruebas import cargar_fotos

from . import services
from .models import (
    EstadoOrden, EventoProgramacion, Frecuencia, OrdenPreventiva, PlanMantenimiento, PoliticaFrecuencia, TipoEvento,
)

User = get_user_model()


class Base(TestCase):
    def setUp(self):
        self.tienda = Tienda.objects.create(nombre='Tienda Centro', codigo='T1')
        self.rack = Rack.objects.create(id_qr='RACK-1', tienda=self.tienda, compresores_media=1)
        self.planta = PlantaElectrica.objects.create(id_qr='PL-1', tienda=self.tienda)
        self.tecnico = User.objects.create_user(username='tec', password='x', rol=Rol.TECNICO)
        self.otro = User.objects.create_user(username='tec2', password='x', rol=Rol.TECNICO)
        self.supervisor = User.objects.create_user(username='sup', password='x', rol=Rol.COORDINADOR)
        # La migración 0006 deja la regla "dos veces al mes"; cada prueba parte sin reglas.
        PoliticaFrecuencia.objects.all().delete()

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
        planes, _ = services.programacion_masiva(self.supervisor, equipos, Frecuencia.MENSUAL, date(2027, 1, 4),
                                                 tecnico=self.tecnico)
        self.assertEqual(planes, 3)
        fechas = {p.equipo.id_qr: p.fecha_inicio for p in PlanMantenimiento.objects.all()}
        self.assertEqual(fechas['RACK-1'], fechas['PL-1'])        # misma tienda → mismo día
        self.assertNotEqual(fechas['RACK-1'], fechas['RACK-2'])   # otra tienda → otro día
        self.assertTrue(all(p.creado_por == self.supervisor for p in PlanMantenimiento.objects.all()))
        self.assertEqual(services.equipos_sin_plan(), [])

    def test_programacion_masiva_por_lotes(self):
        """Con muchos equipos no puede hacer consultas por equipo (tumbaba el servidor: 502)."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        for i in range(60):
            Rack.objects.create(id_qr=f'RACK-L{i}', tienda=self.tienda if i % 2 else
                                Tienda.objects.create(nombre=f'Tienda {i}', codigo=f'L{i}'))
        equipos = services.equipos_sin_plan()
        with CaptureQueriesContext(connection) as q:
            planes, ordenes = services.programacion_masiva(
                self.supervisor, equipos, Frecuencia.MENSUAL, date.today(), tecnico=self.tecnico)
        self.assertEqual(planes, len(equipos))
        self.assertLess(len(q), 40)
        self.assertEqual(OrdenPreventiva.objects.count(), ordenes)
        tickets = list(OrdenPreventiva.objects.order_by('fecha_programada', 'ticket').values_list('ticket', flat=True))
        self.assertEqual(tickets, sorted(tickets))                       # MP-T en orden cronológico
        self.assertEqual(EventoProgramacion.objects.filter(tipo=TipoEvento.PROGRAMADA).count(), ordenes)
        self.assertEqual(EventoProgramacion.objects.filter(tipo=TipoEvento.PLAN_CREADO).count(), planes)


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

        cargar_fotos(registro)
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
        cargar_fotos(registro)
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
            'tolerancia_dias': 3, 'duracion_estimada_min': 60, 'evitar_domingos': '', 'tecnico': self.tecnico.pk,
        })
        self.assertRedirects(resp, reverse('planning:planes'), fetch_redirect_response=False)
        plan = PlanMantenimiento.objects.get()
        self.assertEqual(plan.creado_por, self.supervisor)
        self.assertTrue(plan.ordenes.filter(ticket='MP-T000001', programada_por=self.supervisor).exists())
        # No permite un segundo plan activo para el mismo equipo.
        resp = self.client.post(reverse('planning:plan_nuevo'), {
            'equipo': f'rack:{self.rack.pk}', 'frecuencia': Frecuencia.MENSUAL, 'fecha_inicio': hoy.isoformat(),
            'tolerancia_dias': 3, 'duracion_estimada_min': 60, 'tecnico': self.tecnico.pk,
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
            'duracion_estimada_min': 60, 'activo': 'on', 'tecnico': self.tecnico.pk,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertLess(plan.ordenes.filter(reemplazada=False, fecha_programada__gt=hoy).count(), antes)

    def test_masiva_desde_pantalla(self):
        self.client.login(username='sup', password='x')
        resp = self.client.post(reverse('planning:masiva'), {
            'tipo': 'racks', 'frecuencia': Frecuencia.TRIMESTRAL, 'fecha_inicio': timezone.localdate().isoformat(),
            'dias_reparto': 10, 'tolerancia_dias': 2, 'tecnico': self.tecnico.pk,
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
            'tecnico': self.tecnico.pk,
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


class RolesTest(Base):
    def setUp(self):
        super().setUp()
        self.jefe = User.objects.create_user(username='jefe', password='x', rol=Rol.JEFE)
        self.transversal = User.objects.create_user(username='trans', password='x', rol=Rol.COORDINADOR_TRANSVERSAL)

    def test_permisos_por_rol(self):
        programar = reverse('planning:plan_nuevo')
        frecuencias = reverse('planning:frecuencias')
        ver = [reverse('planning:calendario'), reverse('planning:cumplimiento'),
               reverse('planning:planes'), reverse('planning:linea_tiempo')]
        casos = {
            'sup': {'programar': True, 'frecuencias': False},
            'jefe': {'programar': False, 'frecuencias': True},
            'trans': {'programar': True, 'frecuencias': True},
        }
        for usuario, puede in casos.items():
            self.client.login(username=usuario, password='x')
            for url in ver:
                self.assertEqual(self.client.get(url).status_code, 200, (usuario, url))
            self.assertEqual(self.client.get(programar).status_code == 200, puede['programar'], usuario)
            self.assertEqual(self.client.get(frecuencias).status_code == 200, puede['frecuencias'], usuario)
            self.client.logout()

    def test_jefe_ve_detalle_pero_no_modifica(self):
        orden = services.crear_orden_puntual(self.rack, timezone.localdate() + timedelta(days=2), self.supervisor,
                                             tecnico=self.tecnico)
        self.client.login(username='jefe', password='x')
        resp = self.client.get(reverse('planning:orden', args=[orden.pk]))
        self.assertContains(resp, orden.ticket)
        self.assertNotContains(resp, 'name="accion"')
        self.client.post(reverse('planning:orden', args=[orden.pk]), {'accion': 'asignar', 'tecnico': self.otro.pk})
        orden.refresh_from_db()
        self.assertEqual(orden.tecnico, self.tecnico)

    def test_migracion_supervisor_pasa_a_coordinador(self):
        from importlib import import_module
        from django.apps import apps
        mig = import_module('users.migrations.0002_roles_jefe_coordinador')
        User.objects.filter(pk=self.supervisor.pk).update(rol='supervisor')
        mig.supervisor_a_coordinador(apps, None)
        self.supervisor.refresh_from_db()
        self.assertEqual(self.supervisor.rol, Rol.COORDINADOR)


class FrecuenciaObligatoriaTest(Base):
    def setUp(self):
        super().setUp()
        self.jefe = User.objects.create_user(username='jefe', password='x', rol=Rol.JEFE)
        services.definir_frecuencia('rack', Frecuencia.MENSUAL, self.jefe)

    def test_no_deja_programar_rack_con_otra_frecuencia(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            services.crear_plan(self.rack, self.supervisor, frecuencia=Frecuencia.TRIMESTRAL,
                                fecha_inicio=date(2027, 1, 4), tecnico=self.tecnico)
        self.assertFalse(PlanMantenimiento.objects.exists())
        # Las plantas no tienen regla: cualquier frecuencia sirve.
        services.crear_plan(self.planta, self.supervisor, frecuencia=Frecuencia.TRIMESTRAL,
                            fecha_inicio=date(2027, 1, 4), tecnico=self.tecnico)

    def test_pantalla_rechaza_frecuencia_distinta(self):
        self.client.login(username='sup', password='x')
        resp = self.client.post(reverse('planning:plan_nuevo'), {
            'equipo': f'rack:{self.rack.pk}', 'frecuencia': Frecuencia.SEMANAL,
            'fecha_inicio': timezone.localdate().isoformat(), 'tolerancia_dias': 3,
            'duracion_estimada_min': 60, 'tecnico': self.tecnico.pk,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'frecuencia obligatoria')
        self.assertFalse(PlanMantenimiento.objects.exists())

    def test_masiva_usa_la_regla_del_jefe(self):
        equipos = services.equipos_sin_plan(tipo='racks')
        services.programacion_masiva(self.supervisor, equipos, None, date(2027, 1, 4), tecnico=self.tecnico)
        self.assertEqual(PlanMantenimiento.objects.get().frecuencia, Frecuencia.MENSUAL)

    def test_jefe_cambia_regla_y_ajusta_planes(self):
        plan, _ = services.crear_plan(self.rack, self.supervisor, frecuencia=Frecuencia.MENSUAL,
                                      fecha_inicio=timezone.localdate(), tecnico=self.tecnico)
        self.client.login(username='jefe', password='x')
        resp = self.client.post(reverse('planning:frecuencias'),
                                {'rack': Frecuencia.TRIMESTRAL, 'planta': '', 'ajustar_planes': 'on'})
        self.assertEqual(resp.status_code, 302)
        plan.refresh_from_db()
        self.assertEqual(plan.frecuencia, Frecuencia.TRIMESTRAL)
        self.assertTrue(EventoProgramacion.objects.filter(tipo=TipoEvento.FRECUENCIA_DEFINIDA, usuario=self.jefe).exists())
        self.assertTrue(plan.ordenes.filter(reemplazada=True).exists())


class LineaDeTiempoTest(Base):
    def test_cambio_de_tecnico_conserva_ticket_y_queda_registrado(self):
        hoy = timezone.localdate()
        orden = services.crear_orden_puntual(self.rack, hoy + timedelta(days=3), self.supervisor, tecnico=self.tecnico)
        self.client.login(username='sup', password='x')
        self.client.post(reverse('planning:orden', args=[orden.pk]),
                         {'accion': 'asignar', 'tecnico': self.otro.pk, 'motivo': 'Incapacidad'})
        orden.refresh_from_db()
        services.reprogramar(orden, hoy + timedelta(days=5), 'Tienda cerrada', self.supervisor)
        orden.refresh_from_db()
        self.assertEqual(orden.tecnico, self.otro)
        self.assertEqual(orden.ticket, 'MP-T000001')
        tipos = list(orden.eventos.order_by('momento', 'id').values_list('tipo', flat=True))
        self.assertEqual(tipos, [TipoEvento.PROGRAMADA, TipoEvento.TECNICO_CAMBIADO, TipoEvento.REPROGRAMADA])
        cambio = orden.eventos.get(tipo=TipoEvento.TECNICO_CAMBIADO)
        self.assertEqual(cambio.usuario, self.supervisor)
        self.assertEqual(cambio.datos['tecnico'], [self.tecnico.pk, self.otro.pk])
        self.assertIn('Incapacidad', cambio.detalle)
        resp = self.client.get(reverse('planning:linea_tiempo'), {'ticket': '1'})
        self.assertContains(resp, 'Cambio de técnico')

    def test_cambiar_tecnico_del_plan_reasigna_sin_nuevos_tickets(self):
        plan, creadas = services.crear_plan(self.rack, self.supervisor, frecuencia=Frecuencia.SEMANAL,
                                            fecha_inicio=timezone.localdate(), tecnico=self.tecnico, evitar_domingos=False)
        tickets = set(plan.ordenes.values_list('ticket', flat=True))
        self.client.login(username='sup', password='x')
        resp = self.client.post(reverse('planning:plan_editar', args=[plan.pk]), {
            'frecuencia': Frecuencia.SEMANAL, 'fecha_inicio': plan.fecha_inicio.isoformat(), 'tolerancia_dias': 3,
            'duracion_estimada_min': 60, 'activo': 'on', 'tecnico': self.otro.pk,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(set(plan.ordenes.values_list('ticket', flat=True)), tickets)
        self.assertFalse(plan.ordenes.filter(reemplazada=True).exists())
        self.assertEqual(plan.ordenes.filter(tecnico=self.otro).count(), creadas)
        self.assertEqual(EventoProgramacion.objects.filter(tipo=TipoEvento.TECNICO_CAMBIADO).count(), creadas)

    def test_generacion_registra_evento_por_ticket(self):
        self.plan(creado_por=self.supervisor)
        services.generar_ordenes(dias=90, hoy=date(2027, 1, 1))
        self.assertEqual(EventoProgramacion.objects.filter(tipo=TipoEvento.PROGRAMADA, usuario=self.supervisor).count(), 3)


class LineaDeTiempoZonaTest(Base):
    def test_filtra_por_zona_sin_salirse_del_limite(self):
        cedi, pdv = Zona.objects.create(nombre='Sur-CEDI'), Zona.objects.create(nombre='Sur-PDV')
        Tienda.objects.filter(pk=self.tienda.pk).update(zona=cedi)
        otra = Tienda.objects.create(nombre='Punto Sur', codigo='T2', zona=pdv)
        plan = self.plan()
        plan_pdv = self.plan(rack=Rack.objects.create(id_qr='RACK-9', tienda=otra, compresores_media=1))
        propio = EventoProgramacion.objects.create(tipo=TipoEvento.PROGRAMADA, plan=plan)
        ajeno = EventoProgramacion.objects.create(tipo=TipoEvento.PROGRAMADA, plan=plan_pdv)
        EventoProgramacion.objects.create(tipo=TipoEvento.FRECUENCIA_DEFINIDA)

        def eventos(zona):
            r = self.client.get(reverse('planning:linea_tiempo'), {'zona': zona})
            return [e.pk for e in r.context['pagina']]

        self.client.login(username='sup', password='x')
        self.assertEqual(eventos(pdv.pk), [ajeno.pk])
        self.supervisor.zonas.add(cedi)
        self.assertEqual(eventos(cedi.pk), [propio.pk])
        self.assertEqual(eventos(pdv.pk), [])


class CumplimientoDashboardTest(Base):
    def test_kpis_por_zona_y_tecnico(self):
        from inventory.models import Zona
        norte = Zona.objects.create(nombre='Norte')
        self.tienda.zona = norte
        self.tienda.save()
        hoy = timezone.localdate()
        pasada = hoy - timedelta(days=10)
        a = OrdenPreventiva.objects.create(rack=self.rack, tienda=self.tienda, tecnico=self.tecnico,
                                           fecha_original=pasada, fecha_programada=pasada)
        OrdenPreventiva.objects.create(planta=self.planta, tienda=self.tienda, tecnico=self.otro,
                                       fecha_original=pasada, fecha_programada=pasada)
        a.estado = EstadoOrden.COMPLETADA
        a.completada_en = timezone.now() - timedelta(days=9)
        a.save()
        self.client.login(username='sup', password='x')
        resp = self.client.get(reverse('planning:cumplimiento'), {'periodo': 'trimestre'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['general']['cumplimiento'], 50.0)
        self.assertEqual(resp.context['por_zona'][0]['nombre'], 'Norte')
        por_tecnico = {f['nombre']: f['cumplimiento'] for f in resp.context['por_tecnico']}
        self.assertEqual(por_tecnico, {'tec': 100.0, 'tec2': 0.0})
        self.assertEqual(resp.context['por_tecnico'][0]['nombre'], 'tec2')  # peor primero


class DosVecesAlMesTest(Base):
    def test_dos_por_mes_calendario(self):
        plan = self.plan(frecuencia=Frecuencia.DOS_POR_MES, fecha_inicio=date(2027, 1, 5))
        fechas = [services.fecha_ocurrencia(plan, n) for n in range(4)]
        self.assertEqual(fechas, [date(2027, 1, 5), date(2027, 1, 20), date(2027, 2, 5), date(2027, 2, 20)])

    def test_dos_por_mes_no_se_sale_del_mes(self):
        plan = self.plan(frecuencia=Frecuencia.DOS_POR_MES, fecha_inicio=date(2027, 1, 20))
        fechas = [services.fecha_ocurrencia(plan, n) for n in range(4)]
        self.assertEqual(fechas, [date(2027, 1, 20), date(2027, 1, 31), date(2027, 2, 20), date(2027, 2, 28)])

    def test_generacion_dos_por_mes_idempotente_desde_mitad(self):
        self.plan(frecuencia=Frecuencia.DOS_POR_MES, fecha_inicio=date(2026, 11, 3))
        services.generar_ordenes(dias=60, hoy=date(2027, 1, 10))
        fechas = list(OrdenPreventiva.objects.order_by('fecha_programada').values_list('fecha_programada', flat=True))
        self.assertEqual(fechas, [date(2027, 1, 18), date(2027, 2, 3), date(2027, 2, 18), date(2027, 3, 3)])
        self.assertEqual(services.generar_ordenes(dias=60, hoy=date(2027, 1, 10)), 0)

    def test_migracion_deja_regla_dos_por_mes(self):
        from importlib import import_module
        from django.apps import apps
        import_module('planning.migrations.0006_frecuencia_dos_por_mes').regla_dos_por_mes(apps, None)
        self.assertEqual(services.frecuencia_obligatoria('rack'), Frecuencia.DOS_POR_MES)
        self.assertEqual(services.frecuencia_obligatoria('planta'), Frecuencia.DOS_POR_MES)


class SoloProgramadoTest(Base):
    """Desde la fecha de corte, el preventivo solo se inicia si está programado."""

    def setUp(self):
        super().setUp()
        self.client.login(username='tec', password='x')

    @override_settings(PREVENTIVO_SOLO_PROGRAMADO_DESDE=date(2099, 1, 1))
    def test_antes_del_corte_se_permite_sin_programacion(self):
        self.client.post(reverse('operations:iniciar', args=[self.rack.pk]), {'tipo_actividad': TipoActividad.PREVENTIVO})
        self.assertEqual(RegistroActividad.objects.count(), 1)

    @override_settings(PREVENTIVO_SOLO_PROGRAMADO_DESDE=date(2000, 1, 1))
    def test_despues_del_corte_bloquea_sin_programacion(self):
        resp = self.client.post(reverse('operations:iniciar', args=[self.rack.pk]),
                                {'tipo_actividad': TipoActividad.PREVENTIVO})
        self.assertContains(resp, 'no tiene un preventivo programado')
        self.assertEqual(RegistroActividad.objects.count(), 0)
        # Correctivos y emergencias no dependen de la programación.
        self.client.post(reverse('operations:iniciar', args=[self.rack.pk]), {'tipo_actividad': TipoActividad.CORRECTIVO})
        self.assertEqual(RegistroActividad.objects.count(), 1)

    @override_settings(PREVENTIVO_SOLO_PROGRAMADO_DESDE=date(2000, 1, 1))
    def test_despues_del_corte_permite_si_esta_programado(self):
        orden = services.crear_orden_puntual(self.rack, timezone.localdate(), self.supervisor, tecnico=self.tecnico)
        resp = self.client.get(reverse('operations:ficha', args=[self.rack.pk]))
        self.assertContains(resp, orden.ticket)
        self.client.post(reverse('operations:iniciar', args=[self.rack.pk]), {'tipo_actividad': TipoActividad.PREVENTIVO})
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrden.EN_EJECUCION)

    @override_settings(PREVENTIVO_SOLO_PROGRAMADO_DESDE=date(2000, 1, 1))
    def test_planta_sin_programacion_bloqueada(self):
        resp = self.client.post(reverse('operations:iniciar_planta', args=[self.planta.pk]))
        self.assertContains(resp, 'no tiene un preventivo programado')
        self.assertEqual(RegistroPlanta.objects.count(), 0)


class ReportesCumplimientoTest(Base):
    def test_zona_y_tecnico_salen_de_la_programacion(self):
        from inventory.models import Zona
        self.tienda.zona = Zona.objects.create(nombre='Costa 1 - Norte')
        self.tienda.save()
        hoy = timezone.localdate()
        pasada = hoy.replace(day=1)
        if pasada >= hoy - timedelta(days=3):
            pasada = hoy - timedelta(days=4)  # que ya esté vencida (tolerancia 3)
        hecha = OrdenPreventiva.objects.create(rack=self.rack, tienda=self.tienda, tecnico=self.tecnico,
                                               fecha_original=pasada, fecha_programada=pasada)
        hecha.estado = EstadoOrden.COMPLETADA
        hecha.completada_en = timezone.now()
        hecha.save()
        OrdenPreventiva.objects.create(planta=self.planta, tienda=self.tienda, tecnico=self.otro,
                                       fecha_original=pasada, fecha_programada=pasada)
        self.client.login(username='sup', password='x')
        resp = self.client.get(reverse('analytics:dashboard'), {
            'fecha_inicio': pasada.isoformat(), 'fecha_fin': hoy.isoformat()})
        zona = resp.context['cobertura_por_zona'][0]
        self.assertEqual((zona['zona'], zona['racks_hechos'], zona['racks_total'], zona['racks_pct']),
                         ('Costa 1 - Norte', 1, 1, 100.0))
        self.assertEqual((zona['plantas_hechos'], zona['plantas_total'], zona['plantas_pct']), (0, 1, 0.0))
        tecnicos = {str(t['tecnico']): (t['racks_programados'], t['plantas_programados'])
                    for t in resp.context['cobertura_por_tecnico']}
        self.assertEqual(tecnicos, {'tec': (1, 0), 'tec2': (0, 1)})


class HistorialVisitasReportesTest(Base):
    """La tabla de Reportes muestra lo realizado, con PDF y filtros, y es el inicio de coordinadores y jefe."""

    def test_login_lleva_a_reportes(self):
        jefe = User.objects.create_user(username='jefe', password='x', rol=Rol.JEFE)
        for usuario in ('sup', 'jefe'):
            resp = self.client.post(reverse('users:login'), {'username': usuario, 'password': 'x'})
            self.assertRedirects(resp, reverse('analytics:dashboard'), fetch_redirect_response=False)
            self.client.logout()

    def test_tabla_con_pdf_y_filtros(self):
        ahora = timezone.now()
        rack = RegistroActividad.objects.create(tecnico=self.tecnico, rack=self.rack, tipo_actividad=TipoActividad.PREVENTIVO,
                                                hora_inicio=ahora - timedelta(hours=2), hora_fin=ahora, cerrado=True)
        planta = RegistroPlanta.objects.create(tecnico=self.tecnico, planta=self.planta, fecha=timezone.localdate(),
                                               hora_fin=ahora - timedelta(days=40), cerrado=True)
        RegistroPlanta.objects.filter(pk=planta.pk).update(hora_inicio=ahora - timedelta(days=40))  # auto_now_add
        self.client.login(username='sup', password='x')
        resp = self.client.get(reverse('analytics:dashboard'))
        self.assertContains(resp, 'Historial de visitas')
        self.assertContains(resp, reverse('operations:pdf_rack', args=[rack.pk]))
        self.assertEqual(len(resp.context['historial']), 2)
        resp = self.client.get(reverse('analytics:dashboard'), {'tipo_activo': 'racks'})
        self.assertEqual(len(resp.context['historial']), 1)
        desde = (timezone.localdate() - timedelta(days=5)).isoformat()
        resp = self.client.get(reverse('analytics:dashboard'), {'fecha_inicio': desde})
        self.assertEqual([r.tipo_equipo for r in resp.context['historial']], ['Rack'])


class LogoTest(TestCase):
    def test_logo_en_paginas_y_favicon(self):
        resp = self.client.get(reverse('users:login'))
        self.assertContains(resp, 'icons/sigma-logo.svg')
        self.assertContains(resp, 'rel="manifest"')
        resp = self.client.get('/favicon.ico')
        self.assertEqual(resp.status_code, 301)
        self.assertIn('icons/favicon', resp['Location'])


class BloqueoPostgresTest(TestCase):
    """PostgreSQL rechaza FOR UPDATE con LEFT JOIN (error 500 en la programación masiva)."""

    def test_bloqueo_del_plan_no_une_tablas(self):
        from planning.services import bloqueo_plan
        sql = str(bloqueo_plan(1).query).upper()
        self.assertNotIn('JOIN', sql)

    def test_bloqueos_de_transportes_no_unen_tablas(self):
        from django.contrib.auth import get_user_model
        from transportes.services import paradas_del_dia
        u = get_user_model().objects.create_user('t', password='x')
        self.assertNotIn('JOIN', str(paradas_del_dia(u, date(2026, 1, 1)).select_for_update().query).upper())
