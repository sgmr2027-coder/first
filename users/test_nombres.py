from django.contrib.auth import get_user_model
from django.test import TestCase

from planning.forms import TecnicoField
from users.admin import TecnicoCreationForm
from users.models import Rol


class NombreVisibleTest(TestCase):
    def test_selector_de_tecnico_muestra_el_nombre_completo(self):
        U = get_user_model()
        U.objects.create_user('cariza', password='x', rol=Rol.TECNICO, first_name='Carlos', last_name='Ariza')
        U.objects.create_user('jperez', password='x', rol=Rol.TECNICO, nombre_completo='Juan Pérez')
        U.objects.create_user('sinnombre', password='x', rol=Rol.TECNICO)
        etiquetas = [label for _, label in TecnicoField().choices][1:]
        self.assertIn('Carlos Ariza', etiquetas)
        self.assertIn('Juan Pérez', etiquetas)
        self.assertNotIn('cariza', etiquetas)

    def test_crear_usuario_exige_nombre(self):
        datos = {'username': 'nuevo', 'password1': 'Clave-segura-123', 'password2': 'Clave-segura-123'}
        form = TecnicoCreationForm(data=datos)
        self.assertFalse(form.is_valid())
        self.assertIn('first_name', form.errors)
        form = TecnicoCreationForm(data={**datos, 'first_name': 'Ana', 'last_name': 'Gómez'})
        self.assertTrue(form.is_valid(), form.errors)


class IngresoConArranqueTest(TestCase):
    def test_ingreso_por_pantalla_devuelve_destino(self):
        U = get_user_model()
        U.objects.create_user('ana', password='Clave-segura-123', rol=Rol.TECNICO, first_name='Ana')
        r = self.client.post('/', {'username': 'ana', 'password': 'Clave-segura-123'},
                             HTTP_X_SIGMA_INGRESO='1', secure=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn('url', r.json())
        self.client.logout()
        r = self.client.post('/', {'username': 'ana', 'password': 'mala'}, HTTP_X_SIGMA_INGRESO='1', secure=True)
        self.assertContains(r, 'form-ingreso')
