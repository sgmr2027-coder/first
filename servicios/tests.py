import csv
import io
import re
import shutil
import tempfile
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import URLResolver, get_resolver, reverse
from django.utils import timezone
from pypdf import PdfReader

from inventory.forms import buscar_por_qr
from inventory.models import Compresor, Rack, Tienda, Zona
from operations.models import FotoIntervencion
from operations.test_fotos import imagen
from planning import services as planning
from planning.models import EstadoOrden, Frecuencia, OrdenPreventiva, PlanMantenimiento
from transportes.forms import TransporteForm
from transportes.models import TipoRegistro, TipoTicket
from users.models import Rol, Tecnico

from . import permisos, services
from .models import (
    EmpresaContratista, ItemServicio, OrdenServicio, PlanServicio, TipoEventoServicio, TipoServicio, TrampaGrasa,
)

FOTOS_TEMP = tempfile.mkdtemp()


def tearDownModule():
    shutil.rmtree(FOTOS_TEMP, ignore_errors=True)


@override_settings(MEDIA_ROOT=FOTOS_TEMP)
class Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.zona = Zona.objects.create(nombre='Zona Uno')
        cls.otra_zona = Zona.objects.create(nombre='Zona Dos')
        cls.tienda = Tienda.objects.create(codigo='T-01', nombre='Tienda Centro', zona=cls.zona)
        cls.ajena = Tienda.objects.create(codigo='T-02', nombre='Tienda Lejana', zona=cls.otra_zona)

        def usuario(nombre, rol, **extra):
            return Tecnico.objects.create(username=nombre, first_name=nombre.title(), rol=rol, **extra)

        cls.empresa = EmpresaContratista.objects.create(nombre='Frío Ejemplo SAS')
        cls.otra_empresa = EmpresaContratista.objects.create(nombre='Residuos Ficticios Ltda')
        cls.jefe = usuario('jefe', Rol.JEFE)
        cls.transversal = usuario('transversal', Rol.COORDINADOR_TRANSVERSAL)
        cls.coordinador = usuario('coordinador', Rol.COORDINADOR)
        cls.coordinador.zonas.add(cls.zona)
        cls.planeacion = usuario('planeacion', Rol.PLANEACION)
        cls.tecnico = usuario('tecnico', Rol.TECNICO)
        cls.otro_tecnico = usuario('otrotec', Rol.TECNICO)
        cls.contratista = usuario('contra', Rol.CONTRATISTA, empresa=cls.empresa)
        cls.companero = usuario('contrab', Rol.CONTRATISTA, empresa=cls.empresa)
        cls.rival = usuario('rival', Rol.CONTRATISTA, empresa=cls.otra_empresa)

        cls.rack = Rack.objects.create(id_qr='RACK-A', tienda=cls.tienda, compresores_media=2, compresores_baja=1)
        cls.unidad = Rack.objects.create(id_qr='U1-A', tienda=cls.tienda, clase=Rack.Clase.UNIDAD, compresores_media=1)
        Compresor.objects.create(rack=cls.rack, numero=1, temperatura='media', modelo='ZB-1', serie='S-001')
        cls.trampas = [TrampaGrasa.objects.create(id_qr=f'TG-{n}', tienda=cls.tienda, ubicacion=f'Cocina {n}')
                       for n in range(1, 4)]
        cls.trampa_ajena = TrampaGrasa.objects.create(id_qr='TG-X', tienda=cls.ajena, ubicacion='Panadería')

    def hoy(self):
        return timezone.localdate()

    def orden(self, tipo=TipoServicio.ACEITE, equipos=None, fecha=None, usuario=None, **responsable):
        if equipos is None:
            equipos = [self.rack] if tipo == TipoServicio.ACEITE else self.trampas
        if not responsable:
            responsable = {'empresa': self.empresa}
        return services.programar_una_vez(tipo=tipo, tienda=equipos[0].tienda, equipos=equipos,
                                          fecha=fecha or self.hoy(), usuario=usuario or self.jefe, **responsable)

    def en_ejecucion(self, *args, ejecutor=None, **kwargs):
        orden = self.orden(*args, **kwargs)
        return services.iniciar(orden, ejecutor or orden.tecnico or self.contratista)

    def fotos_obligatorias(self, orden, quien=None):
        self.client.force_login(quien or orden.tecnico or self.contratista)
        for momento in ('antes', 'despues', 'orden'):
            resp = self.subir(orden, momento)
            self.assertEqual(resp.status_code, 200, resp.content)

    def subir(self, orden, momento):
        return self.client.post(reverse('operations:subir_foto', args=['servicio', orden.pk]),
                                {'momento': momento, 'foto': imagen(40, 40)})

    def enviar(self, orden, datos, accion='finalizar'):
        return self.client.post(reverse('servicios:informe', args=[orden.pk]), {**datos, 'accion': accion})


def aceite(item, n, cambio='si', **otros):
    p = f'i{item.pk}c{n}-'
    datos = {p + 'cambio': cambio}
    if cambio == 'si':
        datos.update({p + 'cantidad_retirada': '4,5', p + 'tipo_aceite': 'poe', p + 'cantidad_cargada': '4.25',
                      p + 'nivel_final': 'normal', p + 'fugas': 'no'})
    elif cambio == 'no':
        datos[p + 'motivo'] = 'Sin repuesto'
    datos.update({p + k: v for k, v in otros.items()})
    return datos


def trampa(item, hecho='si', **otros):
    p = f'i{item.pk}-'
    datos = {p + 'hecho': hecho}
    if hecho == 'si':
        datos.update({p + 'nivel': 'alto', p + 'metodo': 'manual', p + 'volumen': '12,5', p + 'tapa': 'bueno',
                      p + 'rejillas': 'regular', p + 'tuberias': 'bueno', p + 'flujo': 'correcta'})
    elif hecho == 'no':
        datos[p + 'motivo'] = 'Cocina en servicio'
    datos.update({p + k: v for k, v in otros.items()})
    return datos


def unir(*partes):
    salida = {'g-ejecutado_por': 'Persona de Prueba'}
    for p in partes:
        salida.update(p)
    return salida


class ModeloTest(Base):

    def test_contratista_exige_empresa_y_los_demas_no_la_guardan(self):
        sin = Tecnico(username='x', rol=Rol.CONTRATISTA)
        sin.set_unusable_password()
        with self.assertRaises(ValidationError):
            sin.full_clean()
        otro = Tecnico(username='y', rol=Rol.TECNICO, empresa=self.empresa)
        otro.set_unusable_password()
        otro.full_clean()
        self.assertIsNone(otro.empresa)

    def test_exactamente_un_responsable(self):
        for i, responsable in enumerate(({}, {'empresa': self.empresa, 'tecnico': self.tecnico})):
            with self.assertRaises(IntegrityError), transaction.atomic():
                OrdenServicio.objects.bulk_create([OrdenServicio(
                    tipo=TipoServicio.ACEITE, tienda=self.tienda, ticket=f'X{i}', fecha_original=self.hoy(),
                    fecha_programada=self.hoy(), fecha_limite=self.hoy(), **responsable)])

    def test_item_lleva_un_solo_equipo(self):
        orden = self.orden()
        with self.assertRaises(IntegrityError), transaction.atomic():
            ItemServicio.objects.create(orden=orden, rack=self.unidad, trampa=self.trampas[0])

    def test_empresa_con_usuarios_no_se_borra(self):
        with self.assertRaises(ProtectedError):
            self.empresa.delete()

    def test_nombre_de_empresa_unico_sin_importar_mayusculas(self):
        with self.assertRaises(ValidationError):
            EmpresaContratista(nombre='  frio   ejemplo sas ').full_clean()

    def test_codigo_de_trampa_unico_contra_todos_los_equipos(self):
        self.assertEqual(buscar_por_qr('tg-1'), self.trampas[0])
        self.client.force_login(self.jefe)
        resp = self.client.post(reverse('inventory:registrar'),
                                {'tipo': 'trampa', 'tienda': self.tienda.pk, 'id_qr': 'rack-a', 'ubicacion': 'x'})
        self.assertContains(resp, 'ya está registrado')


class TicketTest(Base):

    def test_prefijo_segun_responsable_sin_chocar_con_preventivos(self):
        plan = PlanMantenimiento.objects.create(rack=self.rack, frecuencia=Frecuencia.MENSUAL, fecha_inicio=self.hoy(),
                                                tecnico=self.tecnico)
        planning.generar_ordenes(planes=PlanMantenimiento.objects.filter(pk=plan.pk))
        contratista = self.orden()
        tecnico = self.orden(tecnico=self.tecnico)
        self.assertTrue(contratista.ticket.startswith('MP-C'))
        self.assertTrue(tecnico.ticket.startswith('MP-T'))
        self.assertFalse(OrdenPreventiva.objects.filter(ticket=tecnico.ticket).exists())

    def test_reasignar_del_mismo_tipo_conserva_el_ticket_y_cambiar_de_tipo_no(self):
        orden = self.orden()
        ticket = orden.ticket
        orden = services.reasignar(orden, self.jefe, empresa=self.otra_empresa)
        self.assertEqual(orden.ticket, ticket)
        orden = services.reasignar(orden, self.jefe, tecnico=self.tecnico)
        self.assertTrue(orden.ticket.startswith('MP-T'))
        ultimo = orden.eventos.filter(tipo=TipoEventoServicio.REASIGNADA).order_by('pk').last()
        self.assertIn(ticket, ultimo.detalle)
        nuevo = orden.ticket
        orden = services.iniciar(orden, self.tecnico)
        self.assertEqual(orden.ticket, nuevo)

    def test_no_se_reasigna_en_ejecucion(self):
        orden = self.en_ejecucion()
        with self.assertRaises(ValidationError):
            services.reasignar(orden, self.jefe, tecnico=self.tecnico)


class RecurrenciaTest(Base):

    def plan(self, frecuencia, fecha=None, **kw):
        kw = kw or {'empresa': self.empresa}
        return services.crear_plan(tipo=TipoServicio.ACEITE, tienda=self.tienda, equipos=[self.rack, self.unidad],
                                   frecuencia=frecuencia, fecha_inicio=fecha or self.hoy(), usuario=self.jefe, **kw)

    def test_anual_deja_la_proxima_y_es_idempotente(self):
        plan, creadas = self.plan(Frecuencia.ANUAL)
        self.assertEqual(creadas, 1)  # la de hoy; la del año entrante cae fuera de los 90 días
        self.assertEqual(plan.ordenes.get().items.count(), 2)
        self.assertEqual(services.generar_ordenes(), 0)
        services.generar_ordenes(hoy=self.hoy() + timedelta(days=1))
        proximas = plan.ordenes.filter(fecha_programada__gt=self.hoy() + timedelta(days=300))
        self.assertEqual(proximas.count(), 1)
        self.assertEqual(services.generar_ordenes(hoy=self.hoy() + timedelta(days=1)), 0)

    def test_al_completar_se_genera_la_siguiente(self):
        plan, _ = self.plan(Frecuencia.ANUAL, tecnico=self.tecnico)
        orden = services.iniciar(plan.ordenes.get(), self.tecnico)
        self.fotos_obligatorias(orden)
        datos = []
        for item in orden.items.all():
            datos += [aceite(item, n) for n in range(1, max(item.rack.total_compresores, 1) + 1)]
        self.assertEqual(self.enviar(orden, unir(*datos)).status_code, 302)
        siguiente = plan.ordenes.get(estado=EstadoOrden.PROGRAMADA)
        self.assertGreater(siguiente.fecha_programada, self.hoy() + timedelta(days=300))

    def test_pausar_cancela_las_futuras_y_reactivar_las_repone(self):
        plan, creadas = self.plan(Frecuencia.MENSUAL, fecha=self.hoy() + timedelta(days=1))
        self.assertGreaterEqual(creadas, 3)
        services.pausar_plan(plan, False, self.jefe)
        self.assertFalse(plan.ordenes.filter(estado=EstadoOrden.PROGRAMADA).exists())
        self.assertEqual(services.generar_ordenes(), 0)
        services.pausar_plan(plan, True, self.jefe)
        self.assertEqual(plan.ordenes.filter(estado=EstadoOrden.PROGRAMADA).count(), creadas)

    def test_cambiar_solo_el_responsable_reasigna(self):
        plan, _ = self.plan(Frecuencia.MENSUAL, fecha=self.hoy() + timedelta(days=1))
        total = plan.ordenes.count()
        services.editar_plan(plan, equipos=[self.rack, self.unidad], frecuencia=Frecuencia.MENSUAL,
                             fecha_inicio=plan.fecha_inicio, usuario=self.jefe, tecnico=self.tecnico)
        self.assertEqual(plan.ordenes.count(), total)
        self.assertEqual(plan.ordenes.filter(tecnico=self.tecnico, ticket__startswith='MP-T').count(), total)

    def test_el_comando_tambien_los_genera(self):
        plan, _ = self.plan(Frecuencia.MENSUAL)
        plan.ordenes.all().delete()
        salida = io.StringIO()
        call_command('generar_programacion', stdout=salida)
        self.assertIn('aceite y trampas', salida.getvalue())
        self.assertTrue(plan.ordenes.exists())

    def test_cancelar_la_unica_deja_la_proxima(self):
        plan, _ = self.plan(Frecuencia.ANUAL)
        services.cancelar(plan.ordenes.get(), 'Tienda cerrada', self.jefe)
        self.assertEqual(plan.ordenes.filter(estado=EstadoOrden.PROGRAMADA).count(), 1)

    def test_el_cambio_de_aceite_no_toca_el_preventivo_del_rack(self):
        self.plan(Frecuencia.MENSUAL)
        self.assertFalse(OrdenPreventiva.objects.exists())
        self.assertFalse(PlanMantenimiento.objects.exists())


class ProgramarPantallaTest(Base):

    def datos(self, **otros):
        return {'tipo': 'aceite', 'tienda': self.tienda.pk, 'equipos': [self.rack.pk], 'fecha': self.hoy().isoformat(),
                'frecuencia': '', 'tolerancia_dias': 3, 'asignar_a': 'empresa', 'empresa': self.empresa.pk, **otros}

    def test_muestra_los_equipos_marcados(self):
        self.client.force_login(self.jefe)
        html = self.client.get(reverse('servicios:programar'), {'tipo': 'aceite', 'tienda': self.tienda.pk}
                               ).content.decode()
        self.assertEqual(len(re.findall(r'name="equipos"[^>]*checked', html)), 2)
        self.assertNotIn('TG-1', html)

    def test_solo_jefe_y_transversal_programan(self):
        for u in (self.coordinador, self.planeacion, self.tecnico, self.contratista):
            self.client.force_login(u)
            self.assertIn(self.client.post(reverse('servicios:programar'), self.datos()).status_code, (302, 403))
        self.assertFalse(OrdenServicio.objects.exists())
        for u in (self.jefe, self.transversal):
            self.client.force_login(u)
            self.client.post(reverse('servicios:programar'), self.datos())
        self.assertEqual(OrdenServicio.objects.count(), 2)

    def test_jefe_no_gana_los_preventivos(self):
        self.assertTrue(self.jefe.puede_programar_servicios)
        self.assertFalse(self.jefe.puede_programar)

    def test_fecha_pasada_equipos_de_otra_tienda_y_sin_responsable(self):
        self.client.force_login(self.jefe)
        for otros, texto in (
            ({'fecha': (self.hoy() - timedelta(days=1)).isoformat()}, 'fecha pasada'),
            ({'equipos': []}, 'Elige al menos un equipo'),
            ({'equipos': [self.trampas[0].pk + 1000]}, 'válida'),
            ({'empresa': ''}, 'Elige la empresa'),
            ({'asignar_a': 'tecnico'}, 'Elige el técnico'),
        ):
            resp = self.client.post(reverse('servicios:programar'), self.datos(**otros))
            self.assertContains(resp, texto)
        self.assertFalse(OrdenServicio.objects.exists())

    def test_con_frecuencia_crea_plan(self):
        self.client.force_login(self.transversal)
        self.client.post(reverse('servicios:programar'), self.datos(frecuencia='semestral'))
        self.assertEqual(PlanServicio.objects.get().frecuencia, 'semestral')

    def test_selectores_de_tecnico_sin_contratistas(self):
        self.client.force_login(self.transversal)
        for url, params in ((reverse('servicios:programar'), {'tipo': 'aceite', 'tienda': self.tienda.pk}),
                            (reverse('planning:orden_puntual'), {})):
            html = self.client.get(url, params, follow=True).content.decode()
            self.assertNotIn(f'>{self.contratista.nombre_visible}<', html)

    def test_editar_plan_y_pausar_solo_programadores(self):
        plan, _ = services.crear_plan(tipo='aceite', tienda=self.tienda, equipos=[self.rack], frecuencia='mensual',
                                      fecha_inicio=self.hoy(), usuario=self.jefe, empresa=self.empresa)
        url = reverse('servicios:plan_editar', args=[plan.pk])
        self.client.force_login(self.coordinador)
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.post(reverse('servicios:planes'), {'plan': plan.pk, 'activar': '0'})
        self.assertTrue(PlanServicio.objects.get().activo)
        self.client.force_login(self.jefe)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url, self.datos(frecuencia='trimestral'))
        self.assertEqual(PlanServicio.objects.get().frecuencia, 'trimestral')
        self.client.post(reverse('servicios:planes'), {'plan': plan.pk, 'activar': '0'})
        self.assertFalse(PlanServicio.objects.get().activo)


class PermisosOrdenTest(Base):

    def setUp(self):
        self.mia = self.en_ejecucion()
        self.de_rival = self.orden(empresa=self.otra_empresa)
        self.lejana = self.orden(TipoServicio.TRAMPAS, [self.trampa_ajena], tecnico=self.tecnico)
        self.fotos_obligatorias(self.mia)
        self.foto = self.mia.fotos.first()
        self.client.logout()

    def codigo(self, usuario, nombre, orden):
        self.client.force_login(usuario)
        return self.client.get(reverse(f'servicios:{nombre}', args=[orden.pk])).status_code

    def test_quien_ve_cada_ficha_y_pdf(self):
        casos = [
            (self.jefe, self.mia, 200), (self.transversal, self.lejana, 200),
            (self.coordinador, self.mia, 200), (self.coordinador, self.lejana, 404),
            (self.tecnico, self.lejana, 200), (self.tecnico, self.mia, 404), (self.otro_tecnico, self.lejana, 404),
            (self.contratista, self.mia, 200), (self.companero, self.mia, 200),
            (self.contratista, self.de_rival, 404), (self.rival, self.mia, 404), (self.rival, self.de_rival, 200),
        ]
        for usuario, orden, esperado in casos:
            for nombre in ('orden', 'pdf'):
                with self.subTest(usuario=usuario.username, orden=orden.ticket, pantalla=nombre):
                    self.assertEqual(self.codigo(usuario, nombre, orden), esperado)
        self.assertEqual(self.codigo(self.planeacion, 'orden', self.mia), 302)
        self.assertEqual(self.codigo(self.planeacion, 'pdf', self.mia), 302)

    def test_fotos(self):
        url = reverse('operations:foto', args=[self.foto.pk])
        for usuario, esperado in ((self.jefe, 200), (self.coordinador, 200), (self.companero, 200),
                                  (self.rival, 404), (self.tecnico, 404), (self.planeacion, 404)):
            self.client.force_login(usuario)
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, esperado, usuario.username)
            resp.close()
        for usuario in (self.jefe, self.coordinador, self.rival, self.tecnico, self.planeacion):
            self.client.force_login(usuario)
            self.assertEqual(self.subir(self.mia, 'antes').status_code, 404, usuario.username)
            self.assertEqual(self.client.post(reverse('operations:eliminar_foto', args=[self.foto.pk])).status_code,
                             404, usuario.username)
        self.client.force_login(self.companero)
        self.assertEqual(self.client.post(reverse('operations:eliminar_foto', args=[self.foto.pk])).status_code, 200)

    def test_iniciar_e_informe_solo_el_responsable(self):
        for usuario, esperado in ((self.rival, 404), (self.tecnico, 404), (self.jefe, 302), (self.coordinador, 302)):
            self.client.force_login(usuario)
            for nombre in ('iniciar', 'informe'):
                url = reverse(f'servicios:{nombre}', args=[self.mia.pk])
                self.assertEqual(self.client.post(url, {'accion': 'finalizar'}).status_code, esperado, nombre)
        self.mia.refresh_from_db()
        self.assertEqual(self.mia.estado, EstadoOrden.EN_EJECUCION)

    def test_acciones_de_programacion_solo_jefe_y_transversal(self):
        url = reverse('servicios:orden', args=[self.de_rival.pk])
        for usuario in (self.coordinador, self.rival):
            self.client.force_login(usuario)
            self.client.post(url, {'accion': 'cancelar', 'motivo': 'x'})
        self.de_rival.refresh_from_db()
        self.assertEqual(self.de_rival.estado, EstadoOrden.PROGRAMADA)
        self.client.force_login(self.jefe)
        manana = self.hoy() + timedelta(days=1)
        self.client.post(url, {'accion': 'reprogramar', 'fecha': manana.isoformat(), 'motivo': 'Lluvia'})
        self.de_rival.refresh_from_db()
        self.assertEqual(self.de_rival.fecha_programada, manana)
        self.client.post(url, {'accion': 'reasignar', 'responsable': f't:{self.tecnico.pk}'})
        self.de_rival.refresh_from_db()
        self.assertEqual(self.de_rival.tecnico, self.tecnico)
        self.client.post(url, {'accion': 'cancelar', 'motivo': 'Ya no'})
        self.de_rival.refresh_from_db()
        self.assertEqual(self.de_rival.estado, EstadoOrden.CANCELADA)

    def test_contratista_sin_empresa_o_con_empresa_inactiva_no_ve_nada(self):
        self.empresa.activo = False
        self.empresa.save()
        self.assertEqual(self.codigo(self.contratista, 'orden', self.mia), 404)
        self.assertFalse(permisos.ordenes_visibles(Tecnico(rol=Rol.CONTRATISTA)).exists())
        self.client.force_login(self.contratista)
        self.assertContains(self.client.get(reverse('servicios:mis')), 'no tiene una empresa contratista activa')

    def test_la_ficha_del_contratista_no_muestra_notas_ni_linea_de_tiempo(self):
        orden = services.reasignar(self.de_rival, self.jefe, empresa=self.empresa, motivo='Cambio')
        self.client.force_login(self.contratista)
        resp = self.client.get(reverse('servicios:orden', args=[orden.pk]))
        self.assertNotContains(resp, self.otra_empresa.nombre)
        self.assertNotContains(resp, 'Línea de tiempo')

    def test_listados_y_csv_respetan_zonas(self):
        for usuario in (self.coordinador, self.jefe):
            self.client.force_login(usuario)
            html = self.client.get(reverse('servicios:lista')).content.decode()
            texto = b''.join(self.client.get(reverse('servicios:exportar')).streaming_content).decode('utf-8-sig')
            ve = usuario == self.jefe
            self.assertEqual(self.lejana.ticket in html, ve)
            self.assertEqual(self.lejana.ticket in texto, ve)
            self.assertIn(self.mia.ticket, html)
        for usuario in (self.tecnico, self.planeacion, self.contratista):
            self.client.force_login(usuario)
            for nombre in ('lista', 'planes', 'exportar', 'contratistas'):
                self.assertEqual(self.client.get(reverse(f'servicios:{nombre}')).status_code, 302, nombre)

    def test_coordinador_registra_trampas_solo_en_su_zona(self):
        self.client.force_login(self.coordinador)
        for tienda, creada in ((self.ajena, False), (self.tienda, True)):
            self.client.post(reverse('inventory:registrar'), {
                'tipo': 'trampa', 'tienda': tienda.pk, 'id_qr': f'TG-N{tienda.pk}', 'ubicacion': 'Carnes'})
            self.assertEqual(TrampaGrasa.objects.filter(id_qr=f'TG-N{tienda.pk}').exists(), creada)

    def test_empresas_contratistas(self):
        url = reverse('servicios:contratistas')
        self.client.force_login(self.coordinador)
        self.client.post(url, {'nombre': 'Nueva', 'activo': 'on'})
        self.assertFalse(EmpresaContratista.objects.filter(nombre='Nueva').exists())
        self.client.force_login(self.jefe)
        self.client.post(url, {'nombre': 'Nueva', 'activo': 'on', 'reporta_en_sigma': 'on'})
        nueva = EmpresaContratista.objects.get(nombre='Nueva')
        self.assertTrue(nueva.reporta_en_sigma)
        self.client.post(reverse('servicios:contratista', args=[nueva.pk]), {'nombre': 'Nueva'})
        nueva.refresh_from_db()
        self.assertFalse(nueva.activo)
        self.assertFalse(nueva.reporta_en_sigma)


class RecorridoContratistaTest(Base):
    """Recorre TODO el urlconf: cualquier URL nueva queda cerrada para el contratista."""
    PERMITIDAS = {'favicon', 'users:login', 'users:logout', 'servicios:mis', 'servicios:orden', 'servicios:iniciar',
                  'servicios:informe', 'servicios:pdf', 'operations:subir_foto', 'operations:foto',
                  'operations:eliminar_foto', 'firmas:aceptar', 'firmas:documentos', 'firmas:constancia',
                  'firmas:mi_firma', 'firmas:imagen', 'firmas:firmar',
                  'firmas:registrar', 'users:correo'}

    def todas(self, patrones=None, base='/', espacio=''):
        for p in patrones if patrones is not None else get_resolver().url_patterns:
            if isinstance(p, URLResolver):
                yield from self.todas(p.url_patterns, base + str(p.pattern),
                                      f'{espacio}{p.namespace}:' if p.namespace else espacio)
            else:
                yield f'{espacio}{p.name}', base + str(p.pattern)

    def test_todas_las_urls_quedan_cerradas(self):
        self.client.force_login(self.contratista)
        cerradas = 0
        inicio = reverse('servicios:mis')
        for nombre, patron in self.todas():
            if nombre in self.PERMITIDAS or nombre.startswith('admin:') or patron.startswith(('/media', '/static', '/^')):
                continue
            ruta = re.sub(r'<[^>]+>', '1', patron)
            with self.subTest(nombre=nombre, ruta=ruta):
                resp = self.client.get(ruta)
                self.assertEqual((resp.status_code, resp.headers.get('Location')), (302, inicio))
                self.assertEqual(self.client.post(ruta, {}).status_code, 403)
                cerradas += 1
        self.assertGreater(cerradas, 40)

    def test_admin_no_deja_entrar(self):
        self.client.force_login(self.contratista)
        for ruta in ('/admin/', '/admin/users/tecnico/', '/admin/servicios/ordenservicio/'):
            resp = self.client.get(ruta)
            self.assertEqual(resp.status_code, 302, ruta)

    def test_no_sube_fotos_a_otros_registros(self):
        self.client.force_login(self.contratista)
        for tipo, pk in (('rack', self.rack.pk), ('planta', 1), ('aires', 1)):
            url = reverse('operations:subir_foto', args=[tipo, pk])
            resp = self.client.post(url, {'momento': 'antes', 'foto': imagen(10, 10)})
            self.assertIn(resp.status_code, (302, 403, 404))
        self.assertFalse(FotoIntervencion.objects.exists())

    def test_inicio_y_navegacion_minima(self):
        self.assertEqual(self.contratista.pagina_inicio(), 'servicios:mis')
        self.orden()
        self.client.force_login(self.contratista)
        html = self.client.get(reverse('servicios:mis')).content.decode()
        self.assertIn('Tienda Centro', html)
        for nombre in ('inventory:equipos', 'planning:calendario', 'transportes:mis', 'analytics:dashboard',
                       'servicios:lista'):
            self.assertNotIn(f'href="{reverse(nombre)}"', html)

    def test_dos_empresas_aisladas_en_mis_trabajos(self):
        mia = self.orden()
        ajena = self.orden(empresa=self.otra_empresa)
        self.client.force_login(self.contratista)
        resp = self.client.get(reverse('servicios:mis'))
        self.assertContains(resp, mia.ticket)
        self.assertNotContains(resp, ajena.ticket)


class InformeAceiteTest(Base):

    def setUp(self):
        self.pendiente = self.en_ejecucion()
        self.item = self.pendiente.items.get()
        self.client.force_login(self.contratista)

    def todos(self, **kw):
        return [aceite(self.item, n, **kw) for n in (1, 2, 3)]

    def abierta(self):
        self.pendiente.refresh_from_db()
        return self.pendiente.estado == EstadoOrden.EN_EJECUCION

    def test_pantalla(self):
        html = self.client.get(reverse('servicios:informe', args=[self.pendiente.pk])).content.decode()
        for texto in ('Compresor 3', 'ZB-1', 'S-001', 'Aplicar a todos', 'data-momento="certificado"',
                      'data-esperar-fotos'):
            self.assertIn(texto, html)

    def test_cada_obligatorio(self):
        self.fotos_obligatorias(self.pendiente)
        for campo in ('cantidad_retirada', 'tipo_aceite', 'cantidad_cargada', 'nivel_final', 'fugas', 'cambio'):
            datos = unir(*self.todos())
            datos[f'i{self.item.pk}c2-{campo}'] = ''
            resp = self.enviar(self.pendiente, datos)
            self.assertEqual(resp.status_code, 200, campo)
            self.assertIn(campo, resp.context['bloques'][0].compresores[1]['forma'].errors)
            self.assertTrue(self.abierta())
        datos = unir(aceite(self.item, 1), aceite(self.item, 2, 'no', motivo=''), aceite(self.item, 3))
        self.assertContains(self.enviar(self.pendiente, datos), 'Escribe por qué no se cambió')
        datos = unir(*self.todos())
        datos['g-ejecutado_por'] = ''
        self.assertContains(self.enviar(self.pendiente, datos), 'Escribe quién ejecutó')
        self.assertTrue(self.abierta())

    def test_fotos_obligatorias_y_certificado_opcional(self):
        for momento in ('antes', 'despues', 'orden'):
            resp = self.enviar(self.pendiente, unir(*self.todos()))
            self.assertContains(resp, 'Falta al menos una foto')
            self.assertEqual(self.subir(self.pendiente, momento).status_code, 200)
        self.assertEqual(self.enviar(self.pendiente, unir(*self.todos())).status_code, 302)
        self.assertFalse(self.abierta())
        self.assertEqual(self.pendiente.estado, EstadoOrden.COMPLETADA)

    def test_certificado_maximo_dos(self):
        for _ in range(2):
            self.assertEqual(self.subir(self.pendiente, 'certificado').status_code, 200)
        self.assertEqual(self.subir(self.pendiente, 'certificado').status_code, 400)

    def test_nada_escrito_se_pierde_y_coma_decimal(self):
        datos = unir(aceite(self.item, 1), {f'i{self.item.pk}c2-marca_viscosidad': 'Marca X 68',
                                            f'i{self.item.pk}c2-amperaje': 'abc', 'g-observaciones': 'Nota'})
        resp = self.enviar(self.pendiente, datos)
        self.assertContains(resp, 'Marca X 68')
        self.item.refresh_from_db()
        self.assertEqual(self.item.datos['compresores']['1']['cantidad_retirada'], 4.5)
        self.assertEqual(self.item.datos['compresores']['2']['marca_viscosidad'], 'Marca X 68')
        self.pendiente.refresh_from_db()
        self.assertEqual(self.pendiente.observaciones, 'Nota')

    def test_guardar_avance_no_exige_y_lo_continua_un_companero(self):
        self.enviar(self.pendiente, {f'i{self.item.pk}c1-tipo_aceite': 'mineral'}, 'guardar')
        self.assertTrue(self.abierta())
        self.client.force_login(self.companero)
        resp = self.client.get(reverse('servicios:informe', args=[self.pendiente.pk]))
        self.assertEqual(resp.context['bloques'][0].compresores[0]['forma']['tipo_aceite'].value(), 'mineral')

    def test_un_compresor_cambiado_cuenta_como_rack_hecho(self):
        self.fotos_obligatorias(self.pendiente)
        datos = unir(aceite(self.item, 1), aceite(self.item, 2, 'no'), aceite(self.item, 3, 'no'))
        self.enviar(self.pendiente, datos)
        self.item.refresh_from_db()
        self.assertTrue(self.item.hecho)
        self.assertFalse(self.pendiente.pendientes.exists())

    def test_nada_hecho_vuelve_a_programada_sin_exigir_fotos(self):
        datos = {}
        for d in self.todos(cambio='no'):
            datos.update(d)
        self.assertEqual(self.enviar(self.pendiente, datos).status_code, 302)
        self.pendiente.refresh_from_db()
        self.assertEqual(self.pendiente.estado, EstadoOrden.PROGRAMADA)
        self.assertIsNone(self.pendiente.iniciada_en)
        self.assertIn('Sin repuesto', self.pendiente.notas)
        self.assertEqual(OrdenServicio.objects.count(), 1)
        self.assertTrue(self.pendiente.eventos.filter(tipo=TipoEventoServicio.NO_REALIZADA).exists())

    def test_cerrada_no_se_modifica(self):
        self.fotos_obligatorias(self.pendiente)
        self.enviar(self.pendiente, unir(*self.todos()))
        self.enviar(self.pendiente, {'g-observaciones': 'tarde'}, 'guardar')
        self.pendiente.refresh_from_db()
        self.assertEqual(self.pendiente.observaciones, '')
        self.assertEqual(self.subir(self.pendiente, 'antes').status_code, 404)
        foto = self.pendiente.fotos.first()
        self.assertEqual(self.client.post(reverse('operations:eliminar_foto', args=[foto.pk])).status_code, 404)

    def test_liberar_conserva_lo_escrito(self):
        self.subir(self.pendiente, 'antes')
        self.enviar(self.pendiente, aceite(self.item, 1), 'guardar')
        self.client.force_login(self.jefe)
        self.client.post(reverse('servicios:orden', args=[self.pendiente.pk]), {'accion': 'liberar'})
        self.pendiente.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(self.pendiente.estado, EstadoOrden.PROGRAMADA)
        self.assertEqual(self.item.datos['compresores']['1']['tipo_aceite'], 'poe')
        self.assertEqual(self.pendiente.fotos.count(), 1)
        self.client.force_login(self.contratista)
        self.assertEqual(self.client.get(reverse('servicios:informe', args=[self.pendiente.pk])).status_code, 302)
        self.assertEqual(self.subir(self.pendiente, 'antes').status_code, 404)

    def test_no_se_inicia_antes_de_la_ventana(self):
        futura = self.orden(fecha=self.hoy() + timedelta(days=10))
        with self.assertRaises(ValidationError):
            services.iniciar(futura, self.contratista)


class InformeTrampasTest(Base):

    def setUp(self):
        self.pendiente = self.en_ejecucion(TipoServicio.TRAMPAS)
        self.items = list(self.pendiente.items.order_by('pk'))
        self.client.force_login(self.contratista)

    def test_cada_obligatorio(self):
        self.fotos_obligatorias(self.pendiente)
        for campo in ('hecho', 'nivel', 'metodo', 'volumen', 'tapa', 'rejillas', 'tuberias', 'flujo'):
            datos = unir(*[trampa(i) for i in self.items])
            datos[f'i{self.items[0].pk}-{campo}'] = ''
            resp = self.enviar(self.pendiente, datos)
            self.assertEqual(resp.status_code, 200, campo)
            self.assertIn(campo, resp.context['bloques'][0].forma.errors)
        datos = unir(trampa(self.items[0], 'no', motivo=''), *[trampa(i) for i in self.items[1:]])
        self.assertContains(self.enviar(self.pendiente, datos), 'Escribe por qué no se hizo')

    def test_parcial_crea_una_sola_orden_con_lo_pendiente(self):
        self.fotos_obligatorias(self.pendiente)
        datos = unir(trampa(self.items[0]), trampa(self.items[1], 'no'), trampa(self.items[2], 'no'),
                     {'g-receptor': 'Gestor de Prueba', 'g-certificado': 'C-1'})
        self.assertEqual(self.enviar(self.pendiente, datos).status_code, 302)
        self.pendiente.refresh_from_db()
        self.assertEqual(self.pendiente.estado, EstadoOrden.COMPLETADA)
        self.assertEqual(self.pendiente.datos, {'receptor': 'Gestor de Prueba', 'certificado': 'C-1'})
        nueva = self.pendiente.pendientes.get()
        self.assertEqual(nueva.items.count(), 2)
        self.assertEqual(nueva.empresa, self.empresa)
        self.assertNotEqual(nueva.ticket, self.pendiente.ticket)
        self.assertEqual(nueva.fecha_programada, self.hoy() + timedelta(days=self.pendiente.tolerancia_dias))
        self.assertTrue(nueva.eventos.filter(tipo=TipoEventoServicio.PROGRAMADA).exists())


class ContratistaExternoTest(Base):
    """Empresas con aplicación propia: se les asigna y el jefe o el transversal marcan lo hecho."""

    def setUp(self):
        self.roa = EmpresaContratista.objects.get(clave='ROAREFRIGERACION')
        self.trabajo = self.orden(TipoServicio.TRAMPAS, empresa=self.roa)
        self.items = list(self.trabajo.items.order_by('pk'))
        self.url = reverse('servicios:orden', args=[self.trabajo.pk])

    def marcar(self, usuario=None, no_hechos=(), **datos):
        self.client.force_login(usuario or self.jefe)
        cuerpo = {'accion': 'marcar', 'fecha_realizada': self.hoy().isoformat()}
        for item in self.items:
            if item in no_hechos:
                cuerpo[f'motivo_{item.pk}'] = 'No había acceso'
            else:
                cuerpo[f'hecho_{item.pk}'] = 'on'
        return self.client.post(self.url, {**cuerpo, **datos})

    def recargar(self):
        self.trabajo.refresh_from_db()
        return self.trabajo

    def test_la_migracion_crea_la_empresa_y_el_ticket_es_mp_c(self):
        self.assertEqual(self.roa.nombre, 'Roa Refrigeración')
        self.assertFalse(self.roa.reporta_en_sigma)
        self.assertTrue(self.trabajo.ticket.startswith('MP-C'))
        self.client.force_login(self.jefe)
        for url in (reverse('servicios:lista'), reverse('planning:calendario')):
            self.assertContains(self.client.get(url), self.url)
        self.assertContains(self.client.get(reverse('analytics:dashboard')), 'id="servicios"')

    def test_no_se_le_crean_usuarios_y_los_que_tenga_no_ven_nada(self):
        nuevo = Tecnico(username='ext', rol=Rol.CONTRATISTA, empresa=self.roa)
        nuevo.set_unusable_password()
        with self.assertRaises(ValidationError) as error:
            nuevo.full_clean()
        self.assertIn('empresa', error.exception.message_dict)
        nuevo.save()
        self.assertFalse(permisos.ordenes_visibles(nuevo).exists())
        self.client.force_login(nuevo)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_solo_jefe_y_transversal_marcan(self):
        for usuario in (self.coordinador, self.contratista, self.tecnico, self.planeacion):
            self.marcar(usuario)
            self.assertEqual(self.recargar().estado, EstadoOrden.PROGRAMADA, usuario.username)
        self.client.force_login(self.coordinador)
        self.assertNotContains(self.client.get(self.url), 'value="marcar"')
        self.client.force_login(self.transversal)
        self.assertContains(self.client.get(self.url), 'value="marcar"')
        self.marcar(self.transversal)
        self.assertEqual(self.recargar().estado, EstadoOrden.COMPLETADA)

    def test_soporte_con_camara_o_galeria(self):
        self.client.force_login(self.jefe)
        html = self.client.get(self.url).content.decode()
        self.assertRegex(html, r'id="soporte-camara" name="soporte" accept="image/\*" capture="environment">')
        self.assertRegex(html, r'id="soporte" name="soporte" accept="image/\*" multiple>')

    def test_sin_checklist_ni_fotos_queda_la_constancia(self):
        ayer = self.hoy() - timedelta(days=1)
        self.marcar(fecha_realizada=ayer.isoformat(), numero_reporte='R-778', nota='Sin novedades')
        orden = self.recargar()
        self.assertEqual((orden.estado, orden.fecha_realizada, orden.numero_reporte, orden.ejecutado_por),
                         (EstadoOrden.COMPLETADA, ayer, 'R-778', ''))
        self.assertIn('Sin novedades', orden.observaciones + orden.notas)
        self.assertEqual(orden.ejecutado_usuario, self.jefe)
        evento = orden.eventos.get(tipo=TipoEventoServicio.COMPLETADA)
        self.assertEqual(evento.usuario, self.jefe)
        self.assertIn('R-778', evento.detalle)
        resp = self.client.get(self.url)
        self.assertContains(resp, 'Constancia')
        self.assertContains(resp, 'R-778')
        self.assertNotContains(resp, reverse('servicios:pdf', args=[orden.pk]))
        self.assertEqual(self.client.get(reverse('servicios:pdf', args=[orden.pk])).status_code, 404)

    def test_soporte_en_foto(self):
        self.marcar(soporte=imagen(30, 30))
        foto = self.recargar().fotos.get()
        self.assertEqual(foto.momento, 'orden')
        resp = self.client.get(reverse('operations:foto', args=[foto.pk]))
        self.assertEqual(resp.status_code, 200)
        resp.close()

    def test_soporte_invalido_no_cierra(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        resp = self.marcar(soporte=SimpleUploadedFile('x.jpg', b'no es foto'))
        self.assertContains(resp, 'no es una foto')
        self.assertEqual(self.recargar().estado, EstadoOrden.PROGRAMADA)

    def test_fecha_obligatoria_y_no_futura(self):
        for fecha in ('', (self.hoy() + timedelta(days=1)).isoformat()):
            resp = self.marcar(fecha_realizada=fecha)
            self.assertEqual(resp.status_code, 200)
            self.assertIn('fecha_realizada', resp.context['form_marcar'].errors)
        self.assertEqual(self.recargar().estado, EstadoOrden.PROGRAMADA)

    def test_pendientes_con_motivo(self):
        sin_motivo = self.marcar(no_hechos=[self.items[0]], **{f'motivo_{self.items[0].pk}': ''})
        self.assertContains(sin_motivo, 'Escribe por qué no se hizo')
        self.marcar(no_hechos=[self.items[0]])
        self.assertEqual(self.recargar().estado, EstadoOrden.COMPLETADA)
        nueva = self.trabajo.pendientes.get()
        self.assertEqual([i.trampa for i in nueva.items.all()], [self.items[0].trampa])
        self.assertEqual(nueva.empresa, self.roa)

    def test_nada_hecho_sigue_programada(self):
        self.marcar(no_hechos=self.items)
        orden = self.recargar()
        self.assertEqual((orden.estado, orden.fecha_realizada), (EstadoOrden.PROGRAMADA, None))
        self.assertIn('No había acceso', orden.notas)
        self.assertEqual(OrdenServicio.objects.count(), 1)

    def test_a_tiempo_con_la_fecha_de_realizacion_y_csv(self):
        OrdenServicio.objects.filter(pk=self.trabajo.pk).update(
            fecha_programada=self.hoy() - timedelta(days=10), fecha_limite=self.hoy() - timedelta(days=5))
        self.marcar(fecha_realizada=(self.hoy() - timedelta(days=7)).isoformat(), numero_reporte='R-1')
        self.assertTrue(self.recargar().a_tiempo)
        texto = b''.join(self.client.get(reverse('servicios:exportar')).streaming_content).decode('utf-8-sig')
        fila = dict(zip(*list(csv.reader(io.StringIO(texto)))[:2]))
        self.assertEqual((fila['Número de reporte'], fila['A tiempo']), ('R-1', 'Sí'))

    def test_no_existe_para_tecnicos_ni_empresas_que_reportan(self):
        for orden in (self.orden(), self.orden(tecnico=self.tecnico)):
            self.client.force_login(self.jefe)
            url = reverse('servicios:orden', args=[orden.pk])
            self.assertNotContains(self.client.get(url), 'value="marcar"')
            with self.assertRaises(ValidationError):
                services.marcar_hecho(orden, usuario=self.jefe, fecha_realizada=self.hoy())

    def test_no_se_inicia(self):
        with self.assertRaises(ValidationError):
            services.iniciar(self.trabajo, self.contratista)
        self.assertFalse(self.recargar().puede_iniciarse)

    def test_cambiar_el_booleano_conserva_lo_escrito_y_lo_cerrado(self):
        cerrada = self.en_ejecucion(TipoServicio.TRAMPAS)
        self.fotos_obligatorias(cerrada)
        self.enviar(cerrada, unir(*[trampa(i) for i in cerrada.items.all()]))
        abierta = self.en_ejecucion()
        item = abierta.items.get()
        self.client.force_login(self.contratista)
        self.subir(abierta, 'antes')
        self.enviar(abierta, {**aceite(item, 1), 'g-observaciones': 'Escrito antes'}, 'guardar')
        self.empresa.reporta_en_sigma = False
        self.empresa.save()

        self.client.force_login(self.jefe)
        self.assertEqual(self.client.get(reverse('servicios:pdf', args=[cerrada.pk])).status_code, 200)
        cerrada = OrdenServicio.objects.get(pk=cerrada.pk)
        self.assertIsNone(cerrada.fecha_realizada)
        self.client.post(reverse('servicios:orden', args=[abierta.pk]), {
            'accion': 'marcar', 'fecha_realizada': self.hoy().isoformat(), f'hecho_{item.pk}': 'on'})
        abierta.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(abierta.estado, EstadoOrden.COMPLETADA)
        self.assertEqual(abierta.observaciones, 'Escrito antes')
        self.assertEqual(item.datos['compresores']['1']['tipo_aceite'], 'poe')
        self.assertEqual(abierta.fotos.count(), 1)


class PDFTest(Base):

    def texto(self, orden):
        self.client.force_login(self.jefe)
        resp = self.client.get(reverse('servicios:pdf', args=[orden.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        paginas = PdfReader(io.BytesIO(resp.content)).pages
        return ' '.join(p.extract_text() for p in paginas), sum(len(p.images) for p in paginas)

    def test_uno_y_veinte_compresores(self):
        for n in (1, 20):
            rack = Rack.objects.create(id_qr=f'R{n:02}', tienda=self.tienda, compresores_media=n)
            orden = self.orden(equipos=[rack])
            texto, _ = self.texto(orden)
            self.assertIn(f'C{n}', texto)
            self.assertIn(orden.ticket, texto)

    def test_anexo_con_certificado_y_logo(self):
        orden = self.en_ejecucion(TipoServicio.TRAMPAS)
        _, sin_fotos = self.texto(orden)
        self.client.force_login(self.contratista)
        self.subir(orden, 'certificado')
        texto, imagenes = self.texto(orden)
        self.assertEqual(imagenes, sin_fotos + 1)
        self.assertIn('Certificado de disposición', texto)


class IntegracionTest(Base):

    def test_calendario_agenda_y_reportes_sin_mezclar_preventivos(self):
        self.client.force_login(self.transversal)
        antes = self.client.get(reverse('analytics:dashboard'))
        self.assertNotContains(antes, 'id="servicios"')
        kpis = self.client.get(reverse('planning:calendario')).context['kpis']
        orden = self.orden(tecnico=self.tecnico)
        calendario = self.client.get(reverse('planning:calendario'))
        self.assertContains(calendario, reverse('servicios:orden', args=[orden.pk]))
        self.assertEqual(calendario.context['kpis'], kpis)
        self.assertContains(self.client.get(reverse('analytics:dashboard')), 'id="servicios"')
        self.client.force_login(self.tecnico)
        self.assertContains(self.client.get(reverse('planning:mi_agenda')), orden.ticket)
        self.client.force_login(self.otro_tecnico)
        self.assertNotContains(self.client.get(reverse('planning:mi_agenda')), orden.ticket)

    def test_calendario_del_coordinador_solo_su_zona_y_busca_por_ticket(self):
        lejana = self.orden(TipoServicio.TRAMPAS, [self.trampa_ajena])
        self.client.force_login(self.coordinador)
        self.assertNotContains(self.client.get(reverse('planning:calendario')),
                               reverse('servicios:orden', args=[lejana.pk]))
        self.client.force_login(self.jefe)
        resp = self.client.get(reverse('planning:calendario'), {'ticket': lejana.ticket})
        self.assertRedirects(resp, reverse('servicios:orden', args=[lejana.pk]))

    def test_csv(self):
        self.orden(TipoServicio.TRAMPAS)
        self.client.force_login(self.jefe)
        resp = self.client.get(reverse('servicios:exportar'))
        filas = list(csv.reader(io.StringIO(b''.join(resp.streaming_content).decode('utf-8-sig'))))
        self.assertEqual(len(filas), 4)
        self.assertEqual(filas[1][4], self.empresa.nombre)

    def test_transportes_acepta_mp_t_propio_y_rechaza_mp_c(self):
        propia = self.orden(tecnico=self.tecnico)
        ajena = self.orden(tecnico=self.otro_tecnico)
        contratista = self.orden()

        def errores(ticket):
            form = TransporteForm({'tipo_ticket': TipoTicket.MPT, 'numero_ticket': ticket}, usuario=self.tecnico,
                                  tipo=TipoRegistro.VALE)
            form.is_valid()
            return form.errors.get('numero_ticket')

        self.assertIsNone(errores(propia.ticket))
        self.assertTrue(errores(ajena.ticket))
        self.assertTrue(errores(contratista.ticket))

    def test_menu(self):
        for usuario, programa in ((self.jefe, True), (self.transversal, True), (self.coordinador, False)):
            self.client.force_login(usuario)
            html = self.client.get(reverse('servicios:lista')).content.decode()
            self.assertEqual(reverse('servicios:programar') in html, programa, usuario.username)
            self.assertEqual(reverse('servicios:contratistas') in html, programa, usuario.username)

    def test_listado_sin_consultas_por_fila(self):
        self.orden()
        self.client.force_login(self.jefe)
        with CaptureQueriesContext(connection) as uno:
            self.client.get(reverse('servicios:lista'))
        for _ in range(8):
            self.orden()
        with CaptureQueriesContext(connection) as muchos:
            self.client.get(reverse('servicios:lista'))
        self.assertEqual(len(muchos), len(uno))

    def test_inventario_de_trampas(self):
        self.client.force_login(self.jefe)
        resp = self.client.get(reverse('inventory:equipos'), {'tipo': 'trampa'})
        self.assertContains(resp, 'TG-1')
        self.assertContains(resp, 'Cocina 1')
