from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from inventory.models import PlantaElectrica, RegistroPlanta, Tienda, Zona


class RegistroPlantaMarcarCerradoTest(TestCase):
    def setUp(self):
        tienda = Tienda.objects.create(nombre='Tienda Test')
        self.planta = PlantaElectrica.objects.create(
            id_qr='PLANTA-TEST-001',
            tienda=tienda,
            marca='Caterpillar',
        )
        self.tecnico = get_user_model().objects.create_user(
            username='tecnico1', password='testpass123'
        )

    def test_marcar_cerrado_persiste_todos_los_parametros(self):
        registro = RegistroPlanta.objects.create(
            planta=self.planta,
            tecnico=self.tecnico,
            fecha=timezone.now().date(),
        )
        registro.bateria_cantidad = 2
        registro.bateria_modelo = '12V 100Ah'
        registro.voltaje_l1l2 = Decimal('380.00')
        registro.amperaje_a1 = Decimal('10.50')
        registro.observaciones = 'Prueba persistencia'
        registro.marcar_cerrado()

        recargado = RegistroPlanta.objects.get(pk=registro.pk)
        self.assertTrue(recargado.cerrado)
        self.assertEqual(recargado.bateria_cantidad, 2)
        self.assertEqual(recargado.bateria_modelo, '12V 100Ah')
        self.assertEqual(recargado.voltaje_l1l2, Decimal('380.00'))
        self.assertEqual(recargado.amperaje_a1, Decimal('10.50'))
        self.assertEqual(recargado.observaciones, 'Prueba persistencia')


# ─────────────────────────────────────────────────────────────────────────────
# Registro de equipos por usuarios, marcas y estandarización
# ─────────────────────────────────────────────────────────────────────────────
from django.urls import reverse  # noqa: E402

from inventory import normalizacion as norm  # noqa: E402
from inventory.models import Compresor, Marca, Rack  # noqa: E402
from users.models import Rol  # noqa: E402


class NormalizacionTest(TestCase):
    def test_texto_y_clave(self):
        self.assertEqual(norm.texto('  zr  61-kce '), 'ZR 61-KCE')
        self.assertEqual(norm.clave('ab-12 3'), norm.clave('AB123'))

    def test_refrigerante(self):
        for escrito in ('r404a', '404A', 'R 404-A', 'R-404a'):
            self.assertEqual(norm.refrigerante(escrito), 'R-404A')
        self.assertEqual(norm.refrigerante('co2'), 'R-744')
        self.assertEqual(norm.refrigerante(''), '')


class FiltroZonaEquiposTest(TestCase):

    def test_filtra_por_zona_sin_salirse_del_limite(self):
        cedi, pdv = Zona.objects.create(nombre='Sur-CEDI'), Zona.objects.create(nombre='Sur-PDV')
        tiendas = [Tienda.objects.create(nombre=z.nombre + ' tienda', codigo=str(z.pk), zona=z) for z in (cedi, pdv)]
        for n, tienda in enumerate(tiendas):
            Rack.objects.create(id_qr=f'R-{n}', tienda=tienda, compresores_media=1)
        coord = get_user_model().objects.create_user(username='c', password='x', rol=Rol.COORDINADOR)
        jefe = get_user_model().objects.create_user(username='j', password='x', rol=Rol.JEFE)
        coord.zonas.add(cedi)

        def ver(usuario, **params):
            self.client.force_login(usuario)
            r = self.client.get(reverse('inventory:equipos'), params)
            return [e.id_qr for e in r.context['pagina']], [t.pk for t in r.context['tiendas']]

        self.assertEqual(ver(jefe, zona=pdv.pk), (['R-1'], [tiendas[1].pk]))
        self.assertEqual(ver(jefe, zona=pdv.pk, tienda=tiendas[0].pk)[0], ['R-1'])
        self.assertEqual(ver(coord, zona=pdv.pk), ([], []))
        self.assertEqual(len(ver(jefe, zona='x')[0]), 2)


class RegistroEquiposTest(TestCase):
    def setUp(self):
        User = get_user_model()
        Marca.objects.all().delete()
        self.tienda = Tienda.objects.create(nombre='Tienda Centro')
        self.tecnico = User.objects.create_user(username='tec', password='x', rol=Rol.TECNICO)
        self.coord = User.objects.create_user(username='coord', password='x', rol=Rol.COORDINADOR)
        Marca.objects.create(nombre='HUSSMANN', tipo_equipo='rack')
        Marca.objects.create(nombre='CUMMINS', tipo_equipo='planta')
        self.url = reverse('inventory:registrar')

    def _rack(self, **extra):
        datos = {'tipo': 'rack', 'tienda': self.tienda.pk, 'id_qr': ' rack-c01 ', 'marca': 'HUSSMANN',
                 'modelo': 'protocol p2', 'serie': 'sn-001', 'refigerante': 'R-404A', 'ubicacion': ' Cuarto  de máquinas ',
                 'compresores_media': 2, 'compresores_baja': 1,
                 'comp-1-modelo': 'zb45', 'comp-1-serie': 'c-1', 'comp-2-serie': 'c-2', 'comp-3-serie': 'c-3'}
        datos.update(extra)
        return datos

    def test_tecnico_no_registra_equipos(self):
        self.client.force_login(self.tecnico)
        self.assertEqual(self.client.get(self.url, {'tipo': 'rack'}).status_code, 302)
        self.assertEqual(self.client.post(self.url, self._rack()).status_code, 302)
        self.assertFalse(Rack.objects.exists())

    def test_coordinador_registra_rack_estandarizado(self):
        self.client.force_login(self.coord)
        r = self.client.post(self.url, self._rack())
        self.assertEqual(r.status_code, 302)
        rack = Rack.objects.get()
        self.assertEqual((rack.id_qr, rack.modelo, rack.serie), ('RACK-C01', 'PROTOCOL P2', 'SN-001'))
        self.assertEqual(rack.ubicacion, 'Cuarto de máquinas')
        self.assertEqual(rack.registrado_por, self.coord)
        comps = list(rack.detalles_compresores.order_by('numero').values_list('numero', 'temperatura', 'modelo', 'serie'))
        self.assertEqual(comps, [(1, 'media', 'ZB45', 'C-1'), (2, 'media', '', 'C-2'), (3, 'baja', '', 'C-3')])

    def test_codigo_repetido_no_se_registra(self):
        self.client.force_login(self.coord)
        PlantaElectrica.objects.create(id_qr='RACK-C01', tienda=self.tienda)
        r = self.client.post(self.url, self._rack(id_qr='rack c01'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Ese código ya está registrado')
        self.assertFalse(Rack.objects.exists())

    def test_serial_repetido_de_la_misma_marca(self):
        self.client.force_login(self.coord)
        Rack.objects.create(id_qr='OTRO', tienda=self.tienda, marca='HUSSMANN', serie='SN001')
        r = self.client.post(self.url, self._rack())
        self.assertContains(r, 'con el serial')
        self.assertEqual(Rack.objects.count(), 1)

    def test_serial_de_compresor_repetido(self):
        self.client.force_login(self.coord)
        r = self.client.post(self.url, self._rack(**{'comp-2-serie': 'C 1'}))
        self.assertContains(r, 'repetido en los compresores')
        self.assertFalse(Rack.objects.exists())

    def test_marca_fuera_del_listado_o_de_otro_tipo(self):
        self.client.force_login(self.coord)
        r = self.client.post(self.url, self._rack(marca='CUMMINS'))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Rack.objects.exists())

    def test_rack_sin_compresores(self):
        self.client.force_login(self.coord)
        r = self.client.post(self.url, self._rack(compresores_media=0, compresores_baja=0))
        self.assertContains(r, 'al menos un compresor')

    def test_planta_exige_serial_y_capacidad(self):
        self.client.force_login(self.coord)
        base = {'tipo': 'planta', 'tienda': self.tienda.pk, 'id_qr': 'pl-9', 'marca': 'CUMMINS', 'modelo': 'c150'}
        r = self.client.post(self.url, base)
        self.assertContains(r, 'El serial es obligatorio')
        r = self.client.post(self.url, {**base, 'serie': 'x1', 'capacidad_kva': '150'})
        self.assertEqual(r.status_code, 302)
        planta = PlantaElectrica.objects.get()
        self.assertEqual((planta.id_qr, planta.modelo, planta.serie), ('PL-9', 'C150', 'X1'))

    def test_formulario_se_adapta_al_tipo(self):
        self.client.force_login(self.coord)
        rack = self.client.get(self.url, {'tipo': 'rack'})
        self.assertContains(rack, 'name="refigerante"')
        self.assertNotContains(rack, 'name="capacidad_kva"')
        planta = self.client.get(self.url, {'tipo': 'planta'})
        self.assertContains(planta, 'name="capacidad_kva"')
        self.assertNotContains(planta, 'name="refigerante"')
        self.assertNotContains(planta, '>HUSSMANN<')

    def test_verificar_codigo(self):
        self.client.force_login(self.tecnico)
        Rack.objects.create(id_qr='RACK-77', tienda=self.tienda)
        d = self.client.get(reverse('inventory:verificar_codigo'), {'id_qr': 'rack 77'}).json()
        self.assertFalse(d['disponible'])
        d = self.client.get(reverse('inventory:verificar_codigo'), {'id_qr': 'nuevo-1'}).json()
        self.assertTrue(d['disponible'])
        self.assertEqual(d['normalizado'], 'NUEVO-1')


class MarcasTest(TestCase):
    def setUp(self):
        User = get_user_model()
        Marca.objects.all().delete()
        self.tecnico = User.objects.create_user(username='tec', password='x', rol=Rol.TECNICO)
        self.coord = User.objects.create_user(username='coord', password='x', rol=Rol.COORDINADOR)
        self.url = reverse('inventory:marcas')

    def test_coordinador_agrega_marca_en_mayusculas(self):
        self.client.force_login(self.coord)
        self.client.post(self.url, {'nombre': ' kysor  warren ', 'tipo_equipo': 'rack'})
        self.assertEqual(Marca.objects.get().nombre, 'KYSOR WARREN')
        r = self.client.post(self.url, {'nombre': 'Kysor-Warren', 'tipo_equipo': 'rack'})
        self.assertContains(r, 'Ya existe la marca KYSOR WARREN')
        self.assertEqual(Marca.objects.count(), 1)

    def test_tecnico_no_administra_marcas(self):
        self.client.force_login(self.tecnico)
        self.client.post(self.url, {'nombre': 'NUEVA', 'tipo_equipo': 'rack'})
        self.assertFalse(Marca.objects.exists())

    def test_marca_inactiva_no_aparece(self):
        Marca.objects.create(nombre='VIEJA', tipo_equipo='ambos', activo=False)
        self.client.force_login(self.coord)
        r = self.client.get(reverse('inventory:registrar'), {'tipo': 'rack'})
        self.assertNotContains(r, '>VIEJA<')
