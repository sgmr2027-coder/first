"""Neveras y cámaras frigoríficas: estandarización, registro, filas, lista y marcas."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.test import TestCase
from django.urls import reverse

from inventory import normalizacion as norm
from inventory.forms import CamaraForm, NeveraForm, buscar_por_qr
from inventory.models import (
    CamaraFrigorifica, Evaporador, Marca, ModuloNevera, Nevera, Rack, Tienda, Zona,
)
from users.models import Rol


class OracionTest(TestCase):
    def test_primera_en_mayuscula_y_resto_en_minuscula(self):
        self.assertEqual(norm.oracion('  mosTRador '), 'Mostrador')
        self.assertEqual(norm.oracion('  ISLA   de  Carnes'), 'Isla de carnes')
        self.assertEqual(norm.oracion('ÁNGULO'), 'Ángulo')
        self.assertEqual(norm.oracion(None), '')


class Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.zona = Zona.objects.create(nombre='Norte')
        cls.tienda = Tienda.objects.create(nombre='Tienda Alfa', codigo='8001', zona=cls.zona)
        cls.otra_tienda = Tienda.objects.create(nombre='Tienda Beta', codigo='8002', zona=cls.zona)
        cls.coordinador = get_user_model().objects.create_user(username='coord', password='clave-segura',
                                                               rol=Rol.COORDINADOR)
        cls.coordinador.zonas.set([cls.zona])
        cls.rack = Rack.objects.create(id_qr='RACK-1', tienda=cls.tienda, compresores_media=1)
        cls.unidad = Rack.objects.create(id_qr='UND-1', tienda=cls.tienda, clase='unidad', compresores_media=1)
        cls.rack_ajeno = Rack.objects.create(id_qr='RACK-2', tienda=cls.otra_tienda, compresores_media=1)
        Marca.objects.get_or_create(nombre='HUSSMANN', defaults={'tipo_equipo': 'rack'})

    def datos(self, **cambios):
        return {'tienda': self.tienda.pk, 'id_qr': 'nev-1', 'marca': 'HUSSMANN', 'modelo': 'm1', 'serie': '',
                'ubicacion': 'Carnes', 'conexion': 'rack', 'rack': self.rack.pk, 'defrost': 'resistencia',
                'forma': 'mural', 'temperatura': 'conservacion', 'cantidad': 1,
                **self.filas('modulo', 1), **self.filas('evaporador', 1), **cambios}

    def filas(self, prefijo, total, **cambios):
        datos = {}
        for n in range(1, total + 1):
            fila = {'medida_m': '2,5', 'motores': '2', 'vatiaje': '12', 'voltaje': '115 V', **cambios}
            datos.update({f'{prefijo}-{n}-{campo}': valor for campo, valor in fila.items()})
        return datos

    def compresor(self, **cambios):
        return {'compresor_marca': 'embraco', 'compresor_modelo': 'ffi12', 'compresor_rla': '4.5',
                'compresor_lra': '21', 'compresor_voltaje': '115 V', **cambios}

    def formulario(self, clase=NeveraForm, **cambios):
        return clase(self.datos(**cambios), usuario=self.coordinador)


class ConexionTest(Base):

    def test_rack_y_unidad_validos(self):
        for clase in (NeveraForm, CamaraForm):
            for conexion, rack in (('rack', self.rack), ('unidad', self.unidad)):
                form = self.formulario(clase, conexion=conexion, rack=rack.pk)
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.instance.rack, rack)

    def test_rack_obligatorio_de_la_misma_tienda_y_clase(self):
        for cambios, texto in (({'rack': ''}, 'Elige el rack'),
                               ({'rack': self.rack_ajeno.pk}, 'no es de esta tienda'),
                               ({'rack': self.unidad.pk}, 'Elige el rack'),
                               ({'conexion': 'unidad'}, 'Elige la unidad 1 a 1')):
            for clase in (NeveraForm, CamaraForm):
                form = self.formulario(clase, **cambios)
                self.assertFalse(form.is_valid(), cambios)
                self.assertIn(texto, form.errors['rack'][0])

    def test_autocontenida_exige_compresor_y_vacia_el_rack(self):
        form = self.formulario(conexion='autocontenida')
        self.assertFalse(form.is_valid())
        for campo in Nevera.CAMPOS_COMPRESOR:
            self.assertIn(campo, form.errors)
        form = self.formulario(conexion='autocontenida', **self.compresor())
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.instance.rack)
        nevera = form.save()
        self.assertEqual((nevera.compresor_marca, nevera.compresor_modelo, nevera.compresor_rla),
                         ('EMBRACO', 'FFI12', Decimal('4.5')))
        self.assertEqual(nevera.aviso_compresor, '')

    def test_compresor_se_vacia_si_no_es_autocontenida(self):
        form = self.formulario(**self.compresor())
        self.assertTrue(form.is_valid(), form.errors)
        nevera = form.save()
        self.assertEqual((nevera.compresor_marca, nevera.compresor_rla, nevera.compresor_voltaje), ('', None, ''))

    def test_lra_menor_es_aviso_no_error(self):
        form = self.formulario(conexion='autocontenida', **self.compresor(compresor_lra='4'))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIn('LRA', form.instance.aviso_compresor)

    def test_la_camara_no_es_autocontenida(self):
        form = self.formulario(CamaraForm, conexion='autocontenida')
        self.assertFalse(form.is_valid())
        self.assertIn('conexion', form.errors)
        with self.assertRaises(ValidationError):
            CamaraFrigorifica(id_qr='C', tienda=self.tienda, conexion='autocontenida', defrost='resistencia',
                              temperatura='congelacion').full_clean()

    def test_forma_otra(self):
        form = self.formulario(forma='otra', forma_otra='   ')
        self.assertFalse(form.is_valid())
        self.assertIn('forma_otra', form.errors)
        form = self.formulario(forma='otra', forma_otra='  ISLA  Central ')
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().forma_otra, 'Isla central')
        self.assertEqual(list(form.formas_usadas()), ['Isla central'])
        form = self.formulario(id_qr='nev-2', ubicacion='Lácteos', forma_otra='sobra')
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.instance.forma_otra, '')

    def test_no_se_borra_un_rack_con_neveras(self):
        self.formulario().is_valid()
        form = self.formulario()
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        with self.assertRaises(ProtectedError):
            self.rack.delete()


class FilasTest(Base):

    def test_varias_filas_y_coma_decimal(self):
        form = self.formulario(cantidad=30, **self.filas('modulo', 30))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(len(form.filas), 30)
        self.assertEqual(form.filas[0]['medida_m'], Decimal('2.5'))

    def test_cantidad_de_1_a_30(self):
        for cantidad in ('', 0, 31):
            form = self.formulario(cantidad=cantidad)
            self.assertFalse(form.is_valid(), cantidad)
            self.assertIn('cantidad', form.errors)

    def test_datos_de_cada_fila(self):
        for cambios, texto in (({'medida_m': '0'}, 'medida'), ({'medida_m': 'abc'}, 'medida'),
                               ({'motores': '-1'}, 'motores'), ({'motores': ''}, 'motores'),
                               ({'vatiaje': ''}, 'vatiaje'), ({'voltaje': ''}, 'voltaje')):
            form = self.formulario(**self.filas('modulo', 1, **cambios))
            self.assertFalse(form.is_valid(), cambios)
            self.assertIn(texto, ' '.join(form.non_field_errors()))

    def test_sin_motores_no_pide_vatiaje_ni_voltaje(self):
        form = self.formulario(**self.filas('modulo', 1, motores='0', vatiaje='', voltaje=''))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual((form.filas[0]['motores'], form.filas[0]['vatiaje'], form.filas[0]['voltaje']), (0, None, ''))

    def test_reglas_de_la_fila_en_el_modelo(self):
        with self.assertRaises(ValidationError) as error:
            Evaporador(numero=31, medida_m=0, motores=1).full_clean(exclude=['camara'])
        self.assertLessEqual({'numero', 'medida_m', 'vatiaje', 'voltaje'}, set(error.exception.message_dict))


class RegistroTest(Base):

    def setUp(self):
        self.client.force_login(self.coordinador)

    def registrar(self, tipo, **cambios):
        return self.client.post(reverse('inventory:registrar'), {'tipo': tipo, **self.datos(**cambios)})

    def test_formularios_se_muestran(self):
        for tipo in ('nevera', 'camara'):
            respuesta = self.client.get(reverse('inventory:registrar'), {'tipo': tipo})
            self.assertContains(respuesta, 'id="filas"')
            self.assertContains(respuesta, f'data-clase="unidad"')
            self.assertContains(respuesta, 'name="cantidad"')

    def test_registra_nevera_y_camara_con_sus_filas(self):
        self.assertEqual(self.registrar('nevera', cantidad=2, **self.filas('modulo', 2)).status_code, 302)
        nevera = Nevera.objects.get()
        self.assertEqual((nevera.id_qr, nevera.modelo, nevera.registrado_por), ('NEV-1', 'M1', self.coordinador))
        self.assertEqual(list(nevera.modulos.values_list('numero', flat=True)), [1, 2])
        self.assertEqual(self.registrar('camara', id_qr='cam-1', temperatura='congelacion').status_code, 302)
        camara = CamaraFrigorifica.objects.get()
        self.assertEqual(camara.nombre_en_lista, 'Cámara frigorífica · Congelación')
        self.assertEqual(camara.evaporadores.count(), 1)

    def test_al_fallar_se_conservan_las_filas(self):
        respuesta = self.registrar('nevera', cantidad=2, **self.filas('modulo', 2, medida_m='x', voltaje='220 raro'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(Nevera.objects.count(), 0)
        self.assertEqual(ModuloNevera.objects.count(), 0)
        previas = respuesta.context['form'].filas_escritas()
        self.assertEqual([f['voltaje'] for f in previas], ['220 raro', '220 raro'])
        self.assertContains(respuesta, '220 raro')

    def test_codigo_duplicado_entre_tipos(self):
        respuesta = self.registrar('nevera', id_qr='rack-1')
        self.assertIn('id_qr', respuesta.context['form'].errors)
        self.registrar('nevera')
        self.assertIsInstance(buscar_por_qr('NEV 1'), Nevera)
        respuesta = self.registrar('camara')
        self.assertIn('Nevera NEV-1', respuesta.context['form'].errors['id_qr'][0])
        respuesta = self.client.get(reverse('inventory:verificar_codigo'), {'id_qr': 'nev-1'})
        self.assertFalse(respuesta.json()['disponible'])

    def test_lista_y_filtro(self):
        self.registrar('nevera')
        self.registrar('camara', id_qr='cam-1')
        url = reverse('inventory:equipos')
        for tipo, codigo in (('nevera', 'NEV-1'), ('camara', 'CAM-1')):
            respuesta = self.client.get(url, {'tipo': tipo})
            self.assertEqual([e.id_qr for e in respuesta.context['pagina']], [codigo])
        respuesta = self.client.get(url, {'q': 'cam-1'})
        self.assertContains(respuesta, 'Cámara frigorífica · Conservación')

    def test_la_lista_no_hace_consultas_por_equipo(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        def consultas():
            with CaptureQueriesContext(connection) as contexto:
                self.client.get(reverse('inventory:equipos'))
            return len(contexto)

        self.registrar('nevera')
        self.registrar('camara', id_qr='cam-1')
        antes = consultas()
        self.registrar('nevera', id_qr='nev-2', ubicacion='Otra')
        self.registrar('camara', id_qr='cam-2', ubicacion='Otra')
        self.assertEqual(consultas(), antes)

    def test_marcas_de_frio(self):
        Marca.objects.create(nombre='FRIOTEC', tipo_equipo='frio')
        self.assertIn('FRIOTEC', Marca.para('frio').values_list('nombre', flat=True))
        self.assertIn('HUSSMANN', Marca.para('frio').values_list('nombre', flat=True))
        self.assertNotIn('FRIOTEC', Marca.para('rack').values_list('nombre', flat=True))
        self.assertEqual(self.registrar('nevera', marca='FRIOTEC').status_code, 302)
        marcas = self.client.get(reverse('inventory:marcas')).context['marcas']
        self.assertEqual({m.nombre: m.equipos for m in marcas}['FRIOTEC'], 1)

    def test_admin_abre(self):
        self.registrar('nevera')
        admin = get_user_model().objects.create_superuser(username='root', password='clave-segura')
        self.client.force_login(admin)
        for nombre in ('nevera', 'camarafrigorifica'):
            self.assertEqual(self.client.get(reverse(f'admin:inventory_{nombre}_add')).status_code, 200)
        url = reverse('admin:inventory_nevera_change', args=[Nevera.objects.get().pk])
        self.assertContains(self.client.get(url), 'modulos-0-medida_m')
