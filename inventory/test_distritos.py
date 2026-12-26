"""Distritos, zonas principales y subzonas: migración, pantalla Zonas y admin."""
from importlib import import_module

from django.apps import apps
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase
from django.urls import reverse

from users.models import Rol

from .models import Distrito, Zona

User = get_user_model()
migracion = import_module('inventory.migrations.0018_distrito_costa_1')


class MigracionTests(TestCase):
    def test_base_vacia_no_crea_nada(self):
        migracion.agrupar_zonas(apps, None)
        self.assertFalse(Distrito.objects.exists())

    def test_agrupa_y_se_puede_repetir(self):
        norte = Zona.objects.create(nombre='Norte')
        cedi = Zona.objects.create(nombre='Sur-CEDI')
        pdv = Zona.objects.create(nombre='Sur - PDV')
        for _ in range(2):
            migracion.agrupar_zonas(apps, None)
        for zona in (norte, cedi, pdv):
            zona.refresh_from_db()
            self.assertEqual(zona.distrito.nombre, 'Costa 1')
        self.assertEqual(Distrito.objects.count(), 1)
        self.assertEqual((norte.grupo, norte.subzona), ('', ''))
        self.assertEqual((cedi.grupo, cedi.subzona), ('Sur', 'CEDI'))
        self.assertEqual((pdv.grupo, pdv.subzona), ('Sur', 'Puntos de venta'))

    def test_no_pisa_lo_que_ya_tiene_valor(self):
        otro = Distrito.objects.create(nombre='Costa 2')
        cedi = Zona.objects.create(nombre='Sur-CEDI', distrito=otro, grupo='Meridional', subzona='Bodega')
        migracion.agrupar_zonas(apps, None)
        cedi.refresh_from_db()
        self.assertEqual((cedi.distrito, cedi.grupo, cedi.subzona), (otro, 'Meridional', 'Bodega'))


class PantallaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.d1 = Distrito.objects.create(nombre='Costa 1')
        cls.d2 = Distrito.objects.create(nombre='Andes')
        cls.norte = Zona.objects.create(nombre='Norte', distrito=cls.d1)
        cls.cedi = Zona.objects.create(nombre='Sur-CEDI', distrito=cls.d1, grupo='Sur', subzona='CEDI')
        cls.pdv = Zona.objects.create(nombre='Sur-PDV', distrito=cls.d1, grupo='Sur', subzona='Puntos de venta')
        cls.centro = Zona.objects.create(nombre='Centro', distrito=cls.d2)
        cls.jefe = User.objects.create_user(username='jefe', password='x', rol=Rol.JEFE)
        cls.coord = User.objects.create_user(username='coord', password='x', rol=Rol.COORDINADOR)

    def post(self, quien=None, **datos):
        self.client.force_login(quien or self.jefe)
        r = self.client.post(reverse('inventory:zonas'), datos)
        return r, ' '.join(str(m) for m in get_messages(r.wsgi_request))

    def test_la_pantalla_agrupa_las_subzonas(self):
        self.coord.zonas.set([self.cedi])
        self.client.force_login(self.jefe)
        r = self.client.get(reverse('inventory:zonas'))
        self.assertContains(r, 'Subzona de Sur')
        self.assertContains(r, 'casilla-grupo', count=1)
        self.assertContains(r, f'<option value="{self.d1.pk}" selected>Costa 1</option>')
        self.assertContains(r, 'js/zonas.js')

    def test_con_zonas_de_varios_distritos_no_se_elige_ninguno(self):
        self.coord.zonas.set([self.cedi, self.centro])
        self.client.force_login(self.jefe)
        r = self.client.get(reverse('inventory:zonas'))
        self.assertIsNone(r.context['coordinadores'][0].distrito_elegido)

    def test_asigna_zonas_del_distrito(self):
        self.post(accion='coordinador', usuario=self.coord.pk, distrito=self.d1.pk, zonas=[self.cedi.pk, self.pdv.pk])
        self.assertEqual(set(self.coord.zonas.all()), {self.cedi, self.pdv})

    def test_rechaza_zonas_de_otro_distrito_sin_tocar_nada(self):
        self.coord.zonas.set([self.norte])
        _, mensaje = self.post(accion='coordinador', usuario=self.coord.pk, distrito=self.d1.pk,
                               zonas=[self.cedi.pk, self.centro.pk])
        self.assertIn('Centro no es del distrito Costa 1', mensaje)
        self.assertEqual(list(self.coord.zonas.all()), [self.norte])

    def test_sin_distrito_conserva_zonas_de_varios(self):
        self.post(accion='coordinador', usuario=self.coord.pk, distrito='', zonas=[self.cedi.pk, self.centro.pk])
        self.assertEqual(set(self.coord.zonas.all()), {self.cedi, self.centro})

    def test_crear_distrito_sin_repetir(self):
        self.post(accion='crear_distrito', nombre='  Bogotá ')
        for repetido in ('bogota', 'BOGOTÁ', ''):
            self.post(accion='crear_distrito', nombre=repetido)
        self.assertEqual(Distrito.objects.filter(nombre__startswith='Bog').count(), 1)
        self.assertEqual(Distrito.objects.count(), 3)

    def test_crear_subzona_y_exigir_la_pareja(self):
        self.post(accion='crear_zona', nombre='Sur-Frío', distrito=self.d1.pk, grupo='sur', subzona='Frío')
        zona = Zona.objects.get(nombre='Sur-Frío')
        self.assertEqual((zona.distrito, zona.grupo, zona.subzona), (self.d1, 'Sur', 'Frío'))
        _, mensaje = self.post(accion='crear_zona', nombre='Coja', grupo='Sur')
        self.assertIn('Subzona de', mensaje)
        self.assertFalse(Zona.objects.filter(nombre='Coja').exists())
        with self.assertRaises(ValidationError):
            Zona(nombre='Otra', subzona='X').full_clean()

    def test_cambiar_distrito_solo_admin(self):
        self.post(accion='distrito_zona', zona=self.norte.pk, distrito=self.d2.pk)
        self.norte.refresh_from_db()
        self.assertEqual(self.norte.distrito, self.d2)
        r, _ = self.post(self.coord, accion='distrito_zona', zona=self.norte.pk, distrito=self.d1.pk)
        self.assertEqual(r.status_code, 403)

    def test_etiquetas_en_el_admin_de_usuarios(self):
        modelo_admin = admin.site._registry[User]
        campo = modelo_admin.formfield_for_manytomany(User._meta.get_field('zonas'), RequestFactory().get('/'))
        etiquetas = {etiqueta for _, etiqueta in campo.choices}
        self.assertLessEqual({'Costa 1 / Sur / CEDI', 'Costa 1 / Norte'}, etiquetas)
