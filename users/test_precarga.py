from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from servicios.models import EmpresaContratista
from users.models import Rol

PRECARGA = {'X-Sigma-Precarga': '1'}
CACHEABLE = 'private, max-age=10'


# Planeación entra a Transportes, que da 404 mientras el módulo esté en piloto.
@override_settings(TRANSPORTES_ACTIVO=True)
class PrecargaIngresoTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        empresa = EmpresaContratista.objects.create(nombre='Frío Ejemplo SAS')
        cls.usuarios = {
            rol: User.objects.create_user(
                username=f'u_{rol}', password='x', rol=rol,
                empresa=empresa if rol == Rol.CONTRATISTA else None)
            for rol in Rol
        }

    def _inicio(self, rol=Rol.TECNICO):
        return reverse(self.usuarios[rol].pagina_inicio())

    def test_precarga_con_sesion_es_cacheable_unos_segundos(self):
        self.client.force_login(self.usuarios[Rol.TECNICO])
        r = self.client.get(self._inicio(), headers=PRECARGA)
        self.assertEqual(r['Cache-Control'], CACHEABLE)
        vary = [v.strip() for v in r['Vary'].split(',')]
        self.assertIn('Cookie', vary)
        self.assertNotIn('X-Sigma-Precarga', vary)

    def test_sin_cabecera_no_cambia(self):
        self.client.force_login(self.usuarios[Rol.TECNICO])
        r = self.client.get(self._inicio())
        self.assertNotIn('max-age', r.get('Cache-Control', ''))

    def test_sin_sesion_no_es_cacheable(self):
        r = self.client.get(reverse('users:login'), headers=PRECARGA)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('max-age', r.get('Cache-Control', ''))

    def test_redireccion_no_es_cacheable(self):
        self.client.force_login(self.usuarios[Rol.TECNICO])
        r = self.client.get(reverse('users:login'), headers=PRECARGA)
        self.assertEqual(r.status_code, 302)
        self.assertNotIn('max-age', r.get('Cache-Control', ''))

    def test_el_inicio_de_cada_rol_se_puede_precargar(self):
        for rol, usuario in self.usuarios.items():
            with self.subTest(rol=rol):
                self.client.logout()
                ingreso = self.client.post(
                    reverse('users:login'), {'username': usuario.username, 'password': 'x'},
                    headers={'X-Sigma-Ingreso': '1'})
                url = ingreso.json()['url']
                self.assertEqual(url, self._inicio(rol))
                csrf = self.client.cookies['csrftoken'].value
                r = self.client.get(url, headers=PRECARGA)
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r['Cache-Control'], CACHEABLE)
                # Si la precarga cambiara cookies, Vary: Cookie impediría reutilizarla.
                self.assertEqual(self.client.cookies['csrftoken'].value, csrf)


class VerClaveTest(TestCase):
    def test_ojo_oculto_sin_javascript_y_campo_sigue_siendo_clave(self):
        """El ojo lo muestra ingreso.js; el campo siempre llega como contraseña."""
        html = self.client.get(reverse('users:login')).content.decode()
        self.assertRegex(html, r'<button type="button"[^>]*id="ver-clave" hidden')
        self.assertRegex(html, r'<input type="password"[^>]*id="id_password"')
