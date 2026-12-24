"""Para cerrar un informe son obligatorias las fotos de antes, después y orden firmada."""
import json
import re

from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from inventory.models import Rack, RegistroPlanta
from planning import services as programacion
from planning.models import EstadoOrden, OrdenPreventiva

from . import fotos, services as campo, views
from .models import MomentoFoto, RegistroActividad, TipoActividad, VisitaAires
from .pruebas import cargar_fotos, registrar_firma
from .test_aires import Base as BaseAires
from .test_fotos import FotosBase

ETIQUETAS = [m.label for m in fotos.OBLIGATORIAS]


def sin(momento):
    return [m for m in fotos.OBLIGATORIAS if m != momento]


# Un valor por cada campo de la revisión de planta, distinto del que trae el formulario.
PLANTA = {
    'bateria_cantidad': '2', 'bateria_modelo': '12V 100Ah', 'bateria_fecha_instalacion': '2026-03-05',
    'bateria_estado_cargador': 'regular', 'bateria_nivel_carga': 'malo', 'fugas_aceite_combustible': 'malo',
    'nivel_combustible': 'regular', 'tipo_radiador': 'Mezcla', 'nivel_agua_radiador': 'regular',
    'nivel_aceite': 'malo', 'horas_funcionamiento': '1234.5', 'obstruccion': 'malo',
    'voltaje_l1l2': '220.10', 'voltaje_l2l3': '220.20', 'voltaje_l1l3': '220.30', 'voltaje_l1n': '127.10',
    'voltaje_l2n': '127.20', 'voltaje_l3n': '127.30', 'amperaje_a1': '10.10', 'amperaje_a2': '10.20',
    'amperaje_a3': '10.30', 'voltaje_generador': '221.50', 'frecuencia_hz': '60.00', 'rpm': '1800',
    'voltaje_dc_cargador': '13.60', 'arranque_vacio': 'malo', 'prueba_transferencia_carga': 'na',
    'observaciones': 'Revisar la batería <pronto>',
}


class FotosObligatoriasTest(FotosBase):
    def setUp(self):
        super().setUp()
        for registro in (self.rack, self.planta):
            equipo = registro.rack if registro is self.rack else registro.planta
            programacion.crear_orden_puntual(equipo, timezone.localdate(), self.coordinador, tecnico=self.tecnico)
        self.rack.tipo_actividad = TipoActividad.PREVENTIVO
        self.rack.save(update_fields=['tipo_actividad'])
        programacion.vincular_inicio_rack(self.rack)
        programacion.vincular_inicio_planta(self.planta)
        registrar_firma(self.tecnico)

    def cerrar_rack(self):
        return self.client.post(reverse('operations:checkout', args=[self.rack.pk]),
                                {'presion_descarga': '250.5', 'nivel_acumulador': 'alto', 'observaciones': 'Recarga'})

    def cerrar_planta(self):
        return self.client.post(reverse('operations:revision_planta', args=[self.planta.pk]), PLANTA)

    def assert_abierto(self, registro, orden):
        registro.refresh_from_db()
        orden.refresh_from_db()
        self.assertFalse(registro.cerrado)
        self.assertIsNone(registro.hora_fin)
        self.assertEqual(orden.estado, EstadoOrden.EN_EJECUCION)

    def test_campos_de_planta_cubiertos(self):
        self.assertEqual(set(PLANTA), set(views.CAMPOS_REVISION))

    def test_no_cierra_sin_cada_una_y_dice_cual(self):
        casos = ((self.rack, self.cerrar_rack, {'rack__isnull': False}),
                 (self.planta, self.cerrar_planta, {'planta__isnull': False}))
        for registro, cerrar, filtro in casos:
            orden = OrdenPreventiva.objects.get(**filtro)
            for momento in fotos.OBLIGATORIAS:
                with self.subTest(registro=type(registro).__name__, falta=momento.label):
                    registro.fotos.all().delete()
                    cargar_fotos(registro, sin(momento))
                    resp = cerrar()
                    self.assertEqual(resp.status_code, 200)
                    self.assertEqual(resp.context['aviso_fotos'], f'Falta al menos una foto en: {momento.label}.')
                    self.assertContains(resp, 'fotos-faltan" role="alert"')
                    self.assert_abierto(registro, orden)

    def test_sin_ninguna_las_nombra_en_orden_con_una_consulta(self):
        with self.assertNumQueries(1):
            self.assertEqual(fotos.faltantes(self.rack), ETIQUETAS)

    def test_rack_conserva_lo_escrito_y_cierra_al_completar(self):
        url = reverse('operations:checkout', args=[self.rack.pk])
        for resp in (self.cerrar_rack(), self.client.get(url)):
            self.assertContains(resp, 'value="250.5"')
            self.assertContains(resp, 'Recarga</textarea>')
            self.assertContains(resp, '<option value="alto" selected>')
        cargar_fotos(self.rack)
        self.assertContains(self.cerrar_rack(), 'Registro cerrado correctamente')
        self.rack.refresh_from_db()
        self.assertTrue(self.rack.cerrado)
        self.assertIsNotNone(self.rack.hora_fin)
        self.assertEqual(OrdenPreventiva.objects.get(registro_rack=self.rack).estado, EstadoOrden.COMPLETADA)

    def valores_en_pantalla(self, resp):
        datos = re.search(r'<script id="valores-guardados" type="application/json">(.*?)</script>',
                          resp.content.decode(), re.S)
        return {k: str(v) for k, v in json.loads(datos.group(1)).items()}

    def test_planta_conserva_todos_los_campos_y_cierra_al_completar(self):
        url = reverse('operations:revision_planta', args=[self.planta.pk])
        self.assertEqual(self.valores_en_pantalla(self.client.get(url)), {})
        for resp in (self.cerrar_planta(), self.client.get(url)):
            self.assertEqual(self.valores_en_pantalla(resp), PLANTA)
        cargar_fotos(self.planta)
        self.assertRedirects(self.cerrar_planta(), reverse('operations:pdf_planta', args=[self.planta.pk]),
                             fetch_redirect_response=False)
        self.planta.refresh_from_db()
        self.assertTrue(self.planta.cerrado)
        self.assertEqual(OrdenPreventiva.objects.get(registro_planta=self.planta).estado, EstadoOrden.COMPLETADA)

    def test_check_in_marca_la_foto_pero_no_bloquea(self):
        url = reverse('operations:checkin', args=[self.rack.pk])
        resp = self.client.get(url)
        self.assertContains(resp, 'data-obligatoria')
        self.assertContains(resp, 'Tómala antes de empezar el trabajo.')
        self.assertNotContains(resp, 'data-exigir-fotos')
        destino = reverse('operations:checkout', args=[self.rack.pk])
        self.assertRedirects(self.client.post(url, {'corriente1_compresor_1': '3'}), destino)
        self.assertRedirects(self.client.post(reverse('operations:saltar_checkin', args=[self.rack.pk])), destino)

    def test_solo_los_cierres_exigen_en_el_telefono(self):
        for nombre, registro in (('checkout', self.rack), ('revision_planta', self.planta)):
            resp = self.client.get(reverse(f'operations:{nombre}', args=[registro.pk]))
            self.assertContains(resp, 'data-exigir-fotos')
            self.assertContains(resp, 'data-obligatoria', count=3)
            self.assertNotContains(resp, 'data-procesado')

    def test_camara_y_galeria_por_separado(self):
        resp = self.client.get(reverse('operations:checkout', args=[self.rack.pk]))
        html = resp.content.decode()
        camaras = re.findall(r'<input[^>]*entrada-camara[^>]*>', html)
        galerias = re.findall(r'<input[^>]*entrada-galeria[^>]*>', html)
        self.assertEqual((len(camaras), len(galerias)), (3, 3))
        for entrada in camaras:
            self.assertIn('accept="image/*"', entrada)
            self.assertIn('capture="environment"', entrada)
            self.assertNotIn('multiple', entrada)
        for entrada in galerias:
            self.assertIn('accept="image/*"', entrada)
            self.assertIn('multiple', entrada)
            self.assertNotIn('capture', entrada)
        self.assertContains(resp, 'fotos-camara', 3)
        self.assertContains(resp, 'fotos-galeria', 3)

    def test_informe_cerrado_antiguo_sin_fotos_da_su_pdf(self):
        for nombre, registro in (('pdf_rack', self.rack), ('pdf_planta', self.planta)):
            registro.hora_fin = timezone.now()
            registro.marcar_cerrado()
            resp = self.client.get(reverse(f'operations:{nombre}', args=[registro.pk]))
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp['Content-Type'], 'application/pdf')


class VisitaSinFotosTest(BaseAires):
    def setUp(self):
        super().setUp()
        self.programar()
        self.visita = self.iniciar()

    def assert_abierta(self):
        self.visita.refresh_from_db()
        self.assertFalse(self.visita.cerrado)
        self.assertIsNone(self.visita.hora_fin)
        self.assertFalse(OrdenPreventiva.objects.filter(estado=EstadoOrden.COMPLETADA).exists())

    def test_no_cierra_sin_cada_una_y_conserva_lo_escrito(self):
        for momento in fotos.OBLIGATORIAS:
            with self.subTest(falta=momento.label):
                self.visita.fotos.all().delete()
                cargar_fotos(self.visita, sin(momento))
                resp = self.enviar(self.visita, con_fotos=False, extra={'observaciones': 'Nota escrita'})
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.context['aviso_fotos'], f'Falta al menos una foto en: {momento.label}.')
                self.assertContains(resp, 'Nota escrita</textarea>')
                self.assertContains(resp, 'value="4,5"')
                self.assertEqual(list(get_messages(resp.wsgi_request)), [])
                self.assert_abierta()
        cargar_fotos(self.visita)
        self.assertEqual(self.enviar(self.visita, con_fotos=False).status_code, 302)
        self.visita.refresh_from_db()
        self.assertTrue(self.visita.cerrado)
        self.assertTrue(OrdenPreventiva.objects.filter(estado=EstadoOrden.COMPLETADA).exists())

    def test_guardar_avance_no_las_pide(self):
        resp = self.enviar(self.visita, 'guardar')
        self.assertRedirects(resp, reverse('operations:visita_aires', args=[self.visita.pk]))
        self.assert_abierta()

    def test_sin_ningun_aire_revisado_cierra_sin_fotos(self):
        no = {f'r{a.pk}': {'estado': 'no', 'motivo': 'Tienda cerrada'} for a in self.aires}
        self.assertEqual(self.enviar(self.visita, con_fotos=False, **no).status_code, 302)
        self.visita.refresh_from_db()
        self.assertTrue(self.visita.cerrado)

    def test_la_visita_abandonada_se_cierra_sin_fotos(self):
        campo.cerrar_visita_abandonada(self.visita.pk, self.coord)
        self.visita.refresh_from_db()
        self.assertTrue(self.visita.cerrado)
