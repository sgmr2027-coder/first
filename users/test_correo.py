"""Correo corporativo: reglas, pantalla «Mi correo», middleware y admin."""
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from servicios.models import EmpresaContratista
from users import correo
from users.models import Rol

User = get_user_model()
NAVEGAR = {'HTTP_ACCEPT': 'text/html,application/xhtml+xml'}
CON_CORREO = (Rol.COORDINADOR, Rol.COORDINADOR_TRANSVERSAL, Rol.JEFE, Rol.PLANEACION, Rol.CONTRATISTA)


@override_settings(EXIGIR_CORREO=True, CORREO_DOMINIO='olimpica.com.co')
class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa = EmpresaContratista.objects.create(nombre='Frío Ejemplo SAS')
        cls.usuarios = {
            rol: User.objects.create_user(
                username=rol, password='x', rol=rol, first_name='Ana', last_name='Prueba',
                empresa=cls.empresa if rol == Rol.CONTRATISTA else None)
            for rol in Rol.values
        }


class ReglasTests(Base):
    def test_normaliza_y_exige_el_dominio_exacto(self):
        jefe = self.usuarios[Rol.JEFE]
        self.assertEqual(correo.validar(jefe, '  Ana.P@Olimpica.COM.co '), 'ana.p@olimpica.com.co')
        for malo in ('x@otraolimpica.com.co', 'x@mail.olimpica.com.co', 'x@olimpica.com', 'x@gmail.com',
                     'sin-arroba', '', 'a' * 250 + '@olimpica.com.co'):
            with self.subTest(malo), self.assertRaises(ValidationError):
                correo.validar(jefe, malo)

    def test_repetido_sin_decir_de_quien(self):
        User.objects.filter(pk=self.usuarios[Rol.COORDINADOR].pk).update(email='Ana@olimpica.com.co')
        with self.assertRaises(ValidationError) as error:
            correo.validar(self.usuarios[Rol.JEFE], 'ana@olimpica.com.co')
        self.assertNotIn('coordinador', ' '.join(error.exception.messages))

    def test_contratista_usa_el_de_su_empresa(self):
        self.assertEqual(correo.validar(self.usuarios[Rol.CONTRATISTA], 'a@frio.com'), 'a@frio.com')

    def test_pendiente_no_consulta_la_base(self):
        jefe = self.usuarios[Rol.JEFE]
        with self.assertNumQueries(0):
            self.assertTrue(correo.pendiente(jefe))
            jefe.email = 'a@gmail.com'
            self.assertTrue(correo.pendiente(jefe))
            jefe.email = 'a@olimpica.com.co'
            self.assertFalse(correo.pendiente(jefe))
            self.assertFalse(correo.pendiente(self.usuarios[Rol.TECNICO]))


class MiddlewareTests(Base):
    def test_cada_rol(self):
        for rol in CON_CORREO:
            with self.subTest(rol):
                usuario = self.usuarios[rol]
                self.client.force_login(usuario)
                inicio = reverse(usuario.pagina_inicio())
                r = self.client.get(inicio, **NAVEGAR)
                self.assertRedirects(r, f"{reverse('users:correo')}?next={inicio.replace('/', '%2F')}",
                                     fetch_redirect_response=False)
                # Sin ciclo entre los middlewares: la pantalla del correo abre.
                self.assertEqual(self.client.get(r.url, **NAVEGAR).status_code, 200)

    def test_al_tecnico_no_se_le_pide(self):
        self.client.force_login(self.usuarios[Rol.TECNICO])
        inicio = reverse('operations:scanner')
        self.assertEqual(self.client.get(inicio, **NAVEGAR).status_code, 200)
        r = self.client.get(reverse('users:correo'), **NAVEGAR)
        self.assertRedirects(r, inicio, fetch_redirect_response=False)
        self.assertNotContains(self.client.get(inicio), 'Mi correo')

    def test_fetch_y_envios_pasan_y_apagado_no_pide(self):
        self.client.force_login(self.usuarios[Rol.JEFE])
        inicio = reverse('analytics:dashboard')
        self.assertEqual(self.client.get(inicio, HTTP_ACCEPT='application/json').status_code, 200)
        self.assertEqual(self.client.get(inicio, HTTP_X_SIGMA_PRECARGA='1').status_code, 302)
        with override_settings(EXIGIR_CORREO=False):
            self.assertEqual(self.client.get(inicio, **NAVEGAR).status_code, 200)

    @override_settings(EXIGIR_ACEPTACION=True)
    def test_primero_la_aceptacion_sin_ciclos(self):
        for rol in (Rol.JEFE, Rol.CONTRATISTA):
            with self.subTest(rol):
                usuario = self.usuarios[rol]
                self.client.force_login(usuario)
                r = self.client.get(reverse(usuario.pagina_inicio()), follow=True, **NAVEGAR)
                self.assertEqual(r.request['PATH_INFO'], reverse('firmas:aceptar'))
                self.assertEqual(len(r.redirect_chain), 1)

    def test_el_superusuario_entra_al_admin(self):
        jefe = self.usuarios[Rol.JEFE]
        jefe.is_staff = jefe.is_superuser = True
        jefe.save()
        self.client.force_login(jefe)
        self.assertEqual(self.client.get(reverse('admin:index'), **NAVEGAR).status_code, 200)
        self.assertEqual(self.client.get(reverse('analytics:dashboard'), **NAVEGAR).status_code, 302)


class PantallaTests(Base):
    def guardar(self, rol, valor, siguiente=''):
        self.client.force_login(self.usuarios[rol])
        return self.client.post(reverse('users:correo'), {'correo': valor, 'next': siguiente})

    def test_guarda_y_vuelve_a_donde_iba(self):
        r = self.guardar(Rol.JEFE, ' Jefe@Olimpica.com.co', '/equipos/zonas/?a=1')
        self.assertRedirects(r, '/equipos/zonas/?a=1', fetch_redirect_response=False)
        self.assertEqual(User.objects.get(username='jefe').email, 'jefe@olimpica.com.co')
        self.assertContains(self.client.get(reverse('users:correo')), 'Mi correo</a>')

    def test_next_externo_se_ignora(self):
        r = self.guardar(Rol.JEFE, 'jefe@olimpica.com.co', 'https://malo.example/x')
        self.assertRedirects(r, reverse('analytics:dashboard'), fetch_redirect_response=False)

    def test_error_no_guarda(self):
        r = self.guardar(Rol.JEFE, 'x@otraolimpica.com.co')
        self.assertContains(r, 'terminado en @olimpica.com.co')
        self.assertEqual(User.objects.get(username='jefe').email, '')

    def test_texto_segun_quien_es_y_contratista(self):
        self.client.force_login(self.usuarios[Rol.CONTRATISTA])
        self.assertContains(self.client.get(reverse('users:correo')), 'el correo de tu empresa')
        r = self.guardar(Rol.CONTRATISTA, 'a@frio.com')
        self.assertRedirects(r, reverse('servicios:mis'), fetch_redirect_response=False)

    def test_sin_sesion_va_al_ingreso(self):
        r = self.client.get(reverse('users:correo'))
        self.assertEqual(r.status_code, 302)
        self.assertIn('next=', r.url)


class AdminTests(Base):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser('root', password='x'))

    def alta(self, valor, username='nuevo'):
        return self.client.post(reverse('admin:users_tecnico_add'), {
            'username': username, 'first_name': 'Nora', 'last_name': 'Ruiz', 'email': valor,
            'password1': 'Clave-larga-de-prueba-9', 'password2': 'Clave-larga-de-prueba-9',
            'rol': Rol.COORDINADOR, 'activo': 'on',
        })

    def test_alta_valida_el_correo_solo_si_viene(self):
        self.assertContains(self.alta('n@gmail.com'), 'terminado en @olimpica.com.co')
        self.assertEqual(self.alta('N@olimpica.com.co').status_code, 302)
        self.assertEqual(User.objects.get(username='nuevo').email, 'n@olimpica.com.co')
        self.assertContains(self.alta('n@olimpica.com.co', 'otro'), 'ya está registrado')
        self.assertEqual(self.alta('', 'sincorreo').status_code, 302)

    def test_edicion_no_estorba_un_correo_viejo_sin_tocar(self):
        usuario = self.usuarios[Rol.COORDINADOR]
        User.objects.filter(pk=usuario.pk).update(email='Vieja@gmail.com')
        url = reverse('admin:users_tecnico_change', args=[usuario.pk])
        form = self.client.get(url).context['adminform'].form
        datos = {n: form[n].value() for n in form.fields if form[n].value() not in (None, False)}
        datos.update(first_name='Cambiada', date_joined_0='2026-01-01', date_joined_1='08:00:00')
        datos.pop('date_joined', None)
        r = self.client.post(url, datos)
        self.assertEqual(r.status_code, 302, r.context and r.context['adminform'].form.errors)
        usuario.refresh_from_db()
        self.assertEqual((usuario.first_name, usuario.email), ('Cambiada', 'Vieja@gmail.com'))
        datos['email'] = 'otra@gmail.com'
        self.assertContains(self.client.post(url, datos), 'terminado en @olimpica.com.co')
