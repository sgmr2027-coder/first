"""Subzonas del Sur (migración 0014) y encargado de cada zona."""
from importlib import import_module

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

from inventory.models import Tienda, Zona
from users.models import Rol

User = get_user_model()
migracion = import_module('inventory.migrations.0014_sur_cedi_y_sur_pdv')


def usuario(username, rol, *zonas, **extra):
    u = User.objects.create_user(username=username, password='x', rol=rol, first_name=username,
                                 last_name='Prueba', **extra)
    u.zonas.set(zonas)
    return u


def tienda(codigo, zona=None):
    return Tienda.objects.create(nombre=f'Tienda {codigo}', codigo=codigo, zona=zona)


def correr():
    migracion.separar_sur(apps, None)


def foto():
    return (list(Zona.objects.order_by('pk').values_list('pk', 'nombre', 'encargado_id', 'aires_activo')),
            list(Tienda.objects.order_by('pk').values_list('pk', 'zona_id')))


class MigracionSurTest(TestCase):
    def test_renombra_sur_y_cedi_conservando_coordinadores(self):
        sur = Zona.objects.create(nombre='Zona Sur')
        cedi = Zona.objects.create(nombre='CEDI')
        coord = usuario('coord', Rol.COORDINADOR, sur)
        trans = usuario('trans', Rol.COORDINADOR_TRANSVERSAL)
        seis = [tienda(c, sur) for c in migracion.CODIGOS]
        otra = tienda('9999', sur)
        ajena = tienda('1111', cedi)
        correr()
        sur.refresh_from_db()
        cedi.refresh_from_db()
        self.assertEqual((sur.nombre, sur.encargado), ('Sur-PDV', coord))
        self.assertEqual((cedi.nombre, cedi.encargado), ('Sur-CEDI', trans))
        self.assertEqual(list(coord.zonas.all()), [sur])
        for t in seis + [otra, ajena]:
            t.refresh_from_db()
        self.assertEqual({t.zona_id for t in seis}, {cedi.pk})
        self.assertEqual((otra.zona, ajena.zona), (sur, cedi))
        self.assertEqual(Zona.objects.count(), 2)

    def test_crea_cedi_con_los_aires_de_sur_y_es_idempotente(self):
        sur = Zona.objects.create(nombre='Sur', aires_activo=True)
        usuario('coord', Rol.COORDINADOR, sur)
        usuario('trans', Rol.COORDINADOR_TRANSVERSAL)
        t = tienda('8001', sur)
        correr()
        cedi = Zona.objects.get(nombre='Sur-CEDI')
        self.assertTrue(cedi.activo and cedi.aires_activo)
        t.refresh_from_db()
        self.assertEqual(t.zona, cedi)
        antes = foto()
        correr()
        self.assertEqual(foto(), antes)

    def test_varias_candidatas_no_se_renombran(self):
        Zona.objects.create(nombre='Sur')
        Zona.objects.create(nombre='Zona Sur')
        Zona.objects.create(nombre='CEDI')
        Zona.objects.create(nombre='Zona CEDI')
        tienda('8005')
        correr()
        self.assertEqual(sorted(Zona.objects.values_list('nombre', flat=True)),
                         ['CEDI', 'Sur', 'Sur-CEDI', 'Zona CEDI', 'Zona Sur'])

    def test_sin_las_tiendas_solo_pone_encargados(self):
        sur = Zona.objects.create(nombre='Sur')
        coord = usuario('coord', Rol.COORDINADOR, sur)
        tienda('9999', sur)
        correr()
        sur.refresh_from_db()
        self.assertEqual((sur.nombre, sur.encargado, Zona.objects.count()), ('Sur', coord, 1))

    def test_encargados_ambiguos_quedan_vacios_y_no_se_pisan(self):
        norte = Zona.objects.create(nombre='Norte')
        vacia = Zona.objects.create(nombre='Vacía')
        usuario('uno', Rol.COORDINADOR, norte)
        usuario('dos', Rol.COORDINADOR, norte)
        usuario('inactivo', Rol.COORDINADOR, vacia, activo=False)
        usuario('bloqueado', Rol.COORDINADOR, vacia, is_active=False)
        usuario('t1', Rol.COORDINADOR_TRANSVERSAL)
        usuario('t2', Rol.COORDINADOR_TRANSVERSAL)
        elegido = usuario('elegido', Rol.COORDINADOR)
        fija = Zona.objects.create(nombre='Fija', encargado=elegido)
        usuario('tres', Rol.COORDINADOR, fija)
        tienda('7018')
        correr()
        encargados = dict(Zona.objects.values_list('nombre', 'encargado_id'))
        self.assertEqual(encargados, {'Norte': None, 'Vacía': None, 'Sur-CEDI': None, 'Fija': elegido.pk})


class PantallaEncargadoTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.za = Zona.objects.create(nombre='Magdalena')
        cls.zb = Zona.objects.create(nombre='Sur')
        cls.coord = usuario('coord_a', Rol.COORDINADOR, cls.za)
        cls.libre = usuario('coord_libre', Rol.COORDINADOR)
        cls.trans = usuario('trans', Rol.COORDINADOR_TRANSVERSAL)
        cls.jefe = usuario('jefe', Rol.JEFE)
        cls.tec = usuario('tec', Rol.TECNICO)
        cls.baja = usuario('baja', Rol.COORDINADOR, activo=False)

    def poner(self, quien, zona, encargado):
        self.client.force_login(quien)
        return self.client.post(reverse('inventory:zonas'), {
            'accion': 'encargado', 'zona': zona.pk, 'usuario': getattr(encargado, 'pk', encargado)})

    def encargado(self, zona):
        return Zona.objects.get(pk=zona.pk).encargado

    def mensajes(self, resp):
        return [str(m) for m in get_messages(resp.wsgi_request)]

    def test_jefe_y_transversal_asignan_y_quitan(self):
        for quien in (self.jefe, self.trans):
            r = self.poner(quien, self.zb, self.trans)
            self.assertEqual(r.status_code, 302)
            self.assertEqual(self.encargado(self.zb), self.trans)
            self.assertIn(f'Sur: encargado {self.trans}.', self.mensajes(r))
            self.poner(quien, self.zb, '')
            self.assertIsNone(self.encargado(self.zb))

    def test_agrega_la_zona_al_coordinador_que_no_la_tenia(self):
        r = self.poner(self.jefe, self.zb, self.coord)
        self.assertEqual(set(self.coord.zonas.all()), {self.za, self.zb})
        self.assertIn('También se le asignó la zona', ' '.join(self.mensajes(r)))

    def test_coordinador_sin_zonas_sigue_viendo_todas(self):
        self.poner(self.jefe, self.zb, self.libre)
        self.assertEqual(self.encargado(self.zb), self.libre)
        self.assertEqual(list(self.libre.zonas.all()), [])

    def test_solo_administra_puede_cambiarlo(self):
        for quien in (self.coord, self.libre):
            self.assertEqual(self.poner(quien, self.za, quien).status_code, 403)
        self.assertIsNone(self.encargado(self.za))

    def test_usuario_no_valido(self):
        for valor in (self.tec, self.jefe, self.baja, 'abc', 999999):
            self.assertEqual(self.poner(self.jefe, self.za, valor).status_code, 404, valor)
        self.assertIsNone(self.encargado(self.za))

    def test_tarjetas(self):
        self.client.force_login(self.jefe)
        r = self.client.get(reverse('inventory:zonas'))
        # Magdalena tiene un único coordinador; Sur, ninguno.
        self.assertContains(r, 'nadie puede firmar como coordinador', count=1)
        self.assertContains(r, 'value="encargado"', count=2)
        Zona.objects.filter(pk=self.zb.pk).update(encargado=self.trans)
        r = self.client.get(reverse('inventory:zonas'))
        self.assertNotContains(r, 'nadie puede firmar como coordinador')
        self.assertContains(r, f'value="{self.trans.pk}" selected')
        self.client.force_login(self.coord)
        self.assertNotContains(self.client.get(reverse('inventory:zonas')), 'value="encargado"')
