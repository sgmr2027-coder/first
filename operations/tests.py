from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from inventory.models import AireAcondicionado, PlantaElectrica, Rack, RegistroPlanta, Tienda, Zona
from users.models import Rol
from operations.forms import ParametrosEntradaForm, ParametrosSalidaForm
from operations.models import RegistroActividad, TipoActividad
from operations.views import _corriente_por_fase


class ScannerViewTest(TestCase):
    def setUp(self):
        self.tienda_a = Tienda.objects.create(nombre='Tienda A', codigo='A')
        Tienda.objects.create(nombre='Tienda B', codigo='B')
        self.rack = Rack.objects.create(id_qr='RACK-001', tienda=self.tienda_a, activo=True)
        self.planta = PlantaElectrica.objects.create(id_qr='PLANTA-001', tienda=self.tienda_a, activo=True)
        self.tecnico = get_user_model().objects.create_user(
            username='tecnico1', password='testpass123', rol=Rol.TECNICO
        )

    def ver(self):
        self.client.force_login(self.tecnico)
        resp = self.client.get(reverse('operations:scanner'))
        self.assertEqual(resp.status_code, 200)
        return resp

    def tiendas(self):
        return {t['codigo']: t for t in self.ver().context['tiendas_data']}

    def aire(self, tienda, qr, activo=True):
        # bulk_create evita exigir zona con aires: el escáner cuenta aunque esté desactivada.
        AireAcondicionado.objects.bulk_create([AireAcondicionado(
            id_qr=qr, tienda=tienda, tipo='mini_split', ubicacion='Cajas', activo=activo)])

    def test_scanner_requiere_login(self):
        resp = self.client.get(reverse('operations:scanner'))
        self.assertEqual(resp.status_code, 302)

    def test_scanner_redirige_coordinador_a_reportes(self):
        supervisor = get_user_model().objects.create_user(
            username='super1', password='testpass123', rol=Rol.COORDINADOR
        )
        self.client.login(username='super1', password='testpass123')
        resp = self.client.get(reverse('operations:scanner'))
        self.assertRedirects(resp, reverse('analytics:dashboard'))

    def test_scanner_contexto_incluye_datos_de_equipos(self):
        resp = self.ver()
        self.assertEqual(
            resp.context['racks_data'],
            [{'id_qr': 'RACK-001', 'tienda_id': self.tienda_a.pk, 'ubicacion': '', 'clase': 'rack'}],
        )
        self.assertEqual(
            resp.context['plantas_data'],
            [{'id_qr': 'PLANTA-001', 'tienda_id': self.tienda_a.pk, 'ubicacion': ''}],
        )

    def test_scanner_html_incluye_dropdowns_y_datos_json(self):
        html = self.ver().content.decode()
        for ident in ('select_zona', 'select_tienda', 'select_equipo', 'sin_equipos', 'info_aires', 'aires_vacio',
                      'zonas-data', 'tiendas-data', 'zona-inicial', 'racks-data', 'plantas-data'):
            self.assertIn(f'id="{ident}"', html)
        self.assertNotIn('select_tienda_aires', html)
        self.assertIn('"RACK-001"', html)
        self.assertIn('Tienda B', html)

    def test_zona_de_cada_punto_de_venta_y_zonas_data(self):
        norte = Zona.objects.create(nombre='Norte', aires_activo=True)
        cedi = Zona.objects.create(nombre='Cedi')
        Zona.objects.create(nombre='Vacía')
        self.tienda_a.zona = norte
        self.tienda_a.save()
        Tienda.objects.create(nombre='Tienda C', codigo='C', zona=norte)
        Tienda.objects.create(nombre='Tienda D', codigo='D', zona=cedi)
        tiendas = self.tiendas()
        self.assertEqual((tiendas['A']['zona_id'], tiendas['B']['zona_id']), (norte.pk, None))
        self.assertEqual(self.ver().context['zonas_data'], [
            {'id': cedi.pk, 'nombre': 'Cedi', 'aires_activo': False},
            {'id': norte.pk, 'nombre': 'Norte', 'aires_activo': True},
        ])

    def test_zona_inicial_segun_zonas_asignadas(self):
        norte, sur, vacia = (Zona.objects.create(nombre=n) for n in ('Norte', 'Sur', 'Vacía'))
        self.tienda_a.zona = norte
        self.tienda_a.save()
        Tienda.objects.filter(codigo='B').update(zona=sur)
        self.assertIsNone(self.ver().context['zona_inicial'])
        self.tecnico.zonas.set([norte])
        resp = self.ver()
        self.assertEqual(resp.context['zona_inicial'], norte.pk)
        # La zona solo orienta: siguen llegando los puntos de venta de otras zonas.
        self.assertEqual({t['codigo'] for t in resp.context['tiendas_data']}, {'A', 'B'})
        self.tecnico.zonas.set([norte, sur])
        self.assertIsNone(self.ver().context['zona_inicial'])
        self.tecnico.zonas.set([vacia])
        self.assertIsNone(self.ver().context['zona_inicial'])

    def test_conteo_de_aires_activos(self):
        for qr, activo in (('A-1', True), ('A-2', True), ('A-3', True), ('A-4', False)):
            self.aire(self.tienda_a, qr, activo)
        Rack.objects.create(id_qr='RACK-002', tienda=self.tienda_a)
        tiendas = self.tiendas()
        self.assertEqual((tiendas['A']['aires'], tiendas['B']['aires']), (3, 0))
        self.assertEqual(len(self.ver().context['tiendas_data']), 2)

    def test_tiendas_homonimas_conservan_sus_equipos(self):
        otra = Tienda.objects.create(nombre='Tienda A', codigo='A2')
        Rack.objects.create(id_qr='RACK-002', tienda=otra)
        self.assertEqual({e['id_qr']: e['tienda_id'] for e in self.ver().context['racks_data']},
                         {'RACK-001': self.tienda_a.pk, 'RACK-002': otra.pk})

    def test_consultas_no_crecen_con_los_datos(self):
        self.client.force_login(self.tecnico)
        with CaptureQueriesContext(connection) as antes:
            self.client.get(reverse('operations:scanner'))
        for i in range(4):
            zona = Zona.objects.create(nombre=f'Zona {i}')
            tienda = Tienda.objects.create(nombre=f'T{i}', codigo=f'T{i}', zona=zona)
            Rack.objects.create(id_qr=f'R-{i}', tienda=tienda)
            self.aire(tienda, f'AI-{i}')
        with CaptureQueriesContext(connection) as despues:
            self.client.get(reverse('operations:scanner'))
        self.assertEqual(len(despues), len(antes))


class CorrienteCompresorFormsTest(TestCase):
    def setUp(self):
        tienda = Tienda.objects.create(nombre='Tienda A', codigo='A')
        self.rack = Rack.objects.create(
            id_qr='RACK-001', tienda=tienda,
            compresores_media=1, compresores_baja=1, activo=True,
        )

    def test_entrada_genera_3_campos_por_compresor(self):
        form = ParametrosEntradaForm(rack=self.rack)
        self.assertIn('corriente1_compresor_1', form.fields)
        self.assertIn('corriente2_compresor_1', form.fields)
        self.assertIn('corriente3_compresor_1', form.fields)
        self.assertIn('corriente1_compresor_2', form.fields)
        self.assertIn('corriente2_compresor_2', form.fields)
        self.assertIn('corriente3_compresor_2', form.fields)

    def test_salida_genera_3_campos_por_compresor(self):
        form = ParametrosSalidaForm(rack=self.rack)
        self.assertIn('corriente1_compresor_1', form.fields)
        self.assertIn('corriente2_compresor_1', form.fields)
        self.assertIn('corriente3_compresor_1', form.fields)

    def test_entrada_get_compresores_expone_3_corrientes(self):
        form = ParametrosEntradaForm(rack=self.rack)
        grupos = form.get_compresores()
        c1 = grupos['media'][0]
        self.assertIn('corriente_1', c1)
        self.assertIn('corriente_2', c1)
        self.assertIn('corriente_3', c1)

    def test_salida_get_compresores_expone_3_corrientes(self):
        form = ParametrosSalidaForm(rack=self.rack)
        grupos = form.get_compresores()
        c2 = grupos['baja'][0]
        self.assertIn('corriente_1', c2)
        self.assertIn('corriente_2', c2)
        self.assertIn('corriente_3', c2)

    def test_etiquetas_amp_por_fase(self):
        form = ParametrosEntradaForm(rack=self.rack)
        self.assertEqual(form.fields['corriente1_compresor_1'].label, 'Amp 1 (media)')
        self.assertEqual(form.fields['corriente2_compresor_1'].label, 'Amp 2 (media)')
        self.assertEqual(form.fields['corriente3_compresor_1'].label, 'Amp 3 (media)')
        self.assertEqual(form.fields['corriente1_compresor_2'].label, 'Amp 1 (baja)')

    def test_corriente_por_fase_con_3_fases(self):
        datos = {
            'corriente1_compresor_1': '5.5',
            'corriente2_compresor_1': '5.6',
            'corriente3_compresor_1': '5.7',
        }
        self.assertEqual(_corriente_por_fase(datos, 1), ('5.5', '5.6', '5.7'))

    def test_corriente_por_fase_fallback_historico(self):
        datos = {'corriente_compresor_1': '5.5'}
        self.assertEqual(_corriente_por_fase(datos, 1), ('5.5', '—', '—'))

    def test_corriente_por_fase_ausente(self):
        self.assertEqual(_corriente_por_fase({}, 3), ('—', '—', '—'))

    def test_corriente_por_fase_no_cae_con_valor_cero(self):
        datos = {'corriente1_compresor_1': 0.0, 'corriente_compresor_1': '5.5'}
        self.assertEqual(_corriente_por_fase(datos, 1), (0.0, '—', '—'))


class MisIntervencionesViewTest(TestCase):
    def setUp(self):
        self.tienda = Tienda.objects.create(nombre='Tienda A', codigo='A')
        self.rack = Rack.objects.create(id_qr='RACK-001', tienda=self.tienda, activo=True)
        self.planta = PlantaElectrica.objects.create(id_qr='PLANTA-001', tienda=self.tienda, activo=True)
        self.tecnico = get_user_model().objects.create_user(
            username='tecnico1', password='testpass123', rol=Rol.TECNICO
        )

    def _fin_dentro_del_mes(self, dia):
        ahora = timezone.localtime()
        inicio_mes = ahora.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return inicio_mes + timedelta(days=dia - 1, hours=12)

    def _registro_rack(self, cerrado=True, dia_mes=5, tecnico=None, fin=None):
        fin = fin or self._fin_dentro_del_mes(dia_mes)
        return RegistroActividad.objects.create(
            rack=self.rack,
            tecnico=tecnico or self.tecnico,
            tipo_actividad=TipoActividad.PREVENTIVO,
            hora_inicio=fin,
            hora_fin=fin if cerrado else None,
            cerrado=cerrado,
        )

    def _registro_planta(self, cerrado=True, dia_mes=3, tecnico=None, fin=None):
        fin = fin or self._fin_dentro_del_mes(dia_mes)
        registro = RegistroPlanta.objects.create(
            planta=self.planta,
            tecnico=tecnico or self.tecnico,
            fecha=fin.date(),
            cerrado=cerrado,
        )
        if cerrado:
            registro.hora_fin = fin
            registro.save(update_fields=['hora_fin'])
        return registro

    def test_requiere_login(self):
        resp = self.client.get(reverse('operations:mis_intervenciones'))
        self.assertEqual(resp.status_code, 302)

    def test_coordinador_redirigido_a_reportes(self):
        supervisor = get_user_model().objects.create_user(
            username='super1', password='testpass123', rol=Rol.COORDINADOR
        )
        self.client.login(username='super1', password='testpass123')
        resp = self.client.get(reverse('operations:mis_intervenciones'))
        self.assertRedirects(resp, reverse('analytics:dashboard'))

    def test_lista_cerradas_del_mes_ambos_tipos(self):
        self._registro_rack(cerrado=True, dia_mes=5)
        self._registro_planta(cerrado=True, dia_mes=3)
        self.client.login(username='tecnico1', password='testpass123')
        resp = self.client.get(reverse('operations:mis_intervenciones'))
        self.assertEqual(resp.status_code, 200)
        items = resp.context['intervenciones']
        self.assertEqual(len(items), 2)
        self.assertEqual({item['tipo'] for item in items}, {'Rack', 'Planta'})

    def test_excluye_abiertas(self):
        self._registro_rack(cerrado=False, dia_mes=5)
        self.client.login(username='tecnico1', password='testpass123')
        resp = self.client.get(reverse('operations:mis_intervenciones'))
        self.assertEqual(resp.context['intervenciones'], [])

    def test_sin_intervenciones_lista_vacia(self):
        self.client.login(username='tecnico1', password='testpass123')
        resp = self.client.get(reverse('operations:mis_intervenciones'))
        self.assertEqual(resp.context['intervenciones'], [])

    def test_excluye_mes_anterior(self):
        inicio_mes = timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        self._registro_rack(cerrado=True, fin=inicio_mes - timedelta(days=1))
        self._registro_planta(cerrado=True, fin=inicio_mes - timedelta(days=1))
        self.client.login(username='tecnico1', password='testpass123')
        resp = self.client.get(reverse('operations:mis_intervenciones'))
        self.assertEqual(resp.context['intervenciones'], [])

    def test_excluye_frontera_mes_siguiente(self):
        inicio_mes = timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        mes_siguiente = (inicio_mes + timedelta(days=32)).replace(day=1)
        self._registro_rack(cerrado=True, fin=mes_siguiente)
        self.client.login(username='tecnico1', password='testpass123')
        resp = self.client.get(reverse('operations:mis_intervenciones'))
        self.assertEqual(resp.context['intervenciones'], [])

    def test_solo_tecnicos_del_mismo_usuario(self):
        otro_tecnico = get_user_model().objects.create_user(
            username='tecnico2', password='testpass123', rol=Rol.TECNICO
        )
        self._registro_rack(cerrado=True, dia_mes=5, tecnico=otro_tecnico)
        self.client.login(username='tecnico1', password='testpass123')
        resp = self.client.get(reverse('operations:mis_intervenciones'))
        self.assertEqual(resp.context['intervenciones'], [])

    def test_orden_fecha_descendente(self):
        self._registro_rack(cerrado=True, dia_mes=5)
        self._registro_planta(cerrado=True, dia_mes=3)
        self.client.login(username='tecnico1', password='testpass123')
        resp = self.client.get(reverse('operations:mis_intervenciones'))
        fechas = [item['fecha'] for item in resp.context['intervenciones']]
        self.assertEqual(fechas, sorted(fechas, reverse=True))
