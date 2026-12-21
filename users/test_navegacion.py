from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from users.models import Rol


class NavegacionTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.tecnico = User.objects.create_user(username='tec', password='x', rol=Rol.TECNICO)
        self.coord = User.objects.create_user(username='coord', password='x', rol=Rol.COORDINADOR)
        self.jefe = User.objects.create_user(username='jefe', password='x', rol=Rol.JEFE)

    def _areas(self, resp):
        return [a['titulo'] for a in resp.context['menu_areas']]

    def test_coordinador_ve_tres_areas_y_la_actual_marcada(self):
        self.client.force_login(self.coord)
        r = self.client.get(reverse('planning:calendario'))
        self.assertEqual(self._areas(r), ['Seguimiento', 'Programación', 'Equipos'])
        self.assertEqual(r.context['menu_area']['titulo'], 'Programación')
        self.assertContains(r, 'class="funcion activa"')
        self.assertNotContains(r, 'Frecuencias</a>')  # solo jefe y transversal

    def test_cada_area_lista_todas_sus_funciones_y_el_historial(self):
        self.client.force_login(self.coord)
        r = self.client.get(reverse('planning:calendario'))
        self.assertContains(r, 'class="dropdown-menu area-menu"', count=3)
        self.assertContains(r, 'href="/reportes/#historial"')
        for texto in ('Cumplimiento', 'Planes recurrentes', 'Programación masiva', 'Inventario', 'Marcas'):
            self.assertContains(r, texto)

    def test_cabecera_muestra_el_significado_de_sigma(self):
        self.client.force_login(self.coord)
        r = self.client.get(reverse('planning:calendario'))
        self.assertContains(r, 'Sistema Integral de Gestión de Mantenimiento de Activos')
        self.assertContains(r, 'Cerrar sesión', count=2)  # menú del usuario y menú del celular

    def test_jefe_ve_frecuencias_y_no_programa(self):
        self.client.force_login(self.jefe)
        r = self.client.get(reverse('planning:calendario'))
        etiquetas = [i['etiqueta'] for a in r.context['menu_areas'] for i in a['items']]
        self.assertIn('Frecuencias', etiquetas)
        self.assertNotIn('Programación masiva', etiquetas)

    def test_tecnico_tiene_barra_inferior(self):
        self.client.force_login(self.tecnico)
        r = self.client.get(reverse('operations:scanner'))
        self.assertEqual(self._areas(r), ['Mi trabajo', 'Equipos', 'Transportes'])
        self.assertEqual([i['etiqueta'] for i in r.context['menu_inferior']],
                         ['Escanear', 'Agenda', 'Tiendas', 'Ruta'])
        # Los técnicos consultan el inventario, pero no registran equipos.
        etiquetas = [i['etiqueta'] for a in r.context['menu_areas'] for i in a['items']]
        self.assertIn('Inventario', etiquetas)
        self.assertNotIn('Registrar equipo', etiquetas)

    def test_ingreso_sin_menu(self):
        r = self.client.get(reverse('users:login'))
        self.assertNotContains(r, 'class="cabecera"')
        self.assertContains(r, 'SIGMA')
