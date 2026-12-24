"""Aceptación de datos, firma dibujada, firmas de informes y sus PDF."""
import base64
import io
import re
from datetime import datetime, time, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.test import TestCase, override_settings
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from PIL import Image, ImageDraw
from pypdf import PdfReader

from inventory.models import AireAcondicionado, PlantaElectrica, Rack, RegistroPlanta, Tienda, Zona
from operations.models import RegistroActividad, RevisionAire, TipoActividad, VisitaAires
from operations.pruebas import cargar_fotos
from planning.models import EstadoOrden
from servicios import services as servicios
from servicios.models import EmpresaContratista, OrdenServicio, TipoServicio, TrampaGrasa
from users.models import Rol

from . import documentos, services
from .models import Aceptacion, FirmaDibujada, FirmaInforme, Metodo, VersionDocumento

User = get_user_model()
EXIGIR = override_settings(EXIGIR_ACEPTACION=True)
NAVEGAR = {'HTTP_ACCEPT': 'text/html,application/xhtml+xml'}


def dibujo(trazo=True, ancho=600, alto=200, formato='PNG'):
    imagen = Image.new('RGBA', (ancho, alto), (0, 0, 0, 0))
    if trazo:
        ImageDraw.Draw(imagen).line([(30, 150), (200, 40), (350, 160), (500, 60)], fill=(20, 20, 20, 255), width=5)
    salida = io.BytesIO()
    (imagen if formato == 'PNG' else imagen.convert('RGB')).save(salida, formato)
    return 'data:image/png;base64,' + base64.b64encode(salida.getvalue()).decode('ascii')


def texto_pdf(contenido):
    texto = ' '.join(p.extract_text() for p in PdfReader(io.BytesIO(contenido)).pages)
    return re.sub(r'\s+', ' ', texto)


class Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        def usuario(nombre, rol, **extra):
            return User.objects.create_user(username=nombre, password='clave-segura', rol=rol,
                                            first_name=nombre.title(), last_name='Prueba', **extra)

        cls.zona = Zona.objects.create(nombre='Sur-CEDI')
        cls.otra_zona = Zona.objects.create(nombre='Norte')
        cls.tienda = Tienda.objects.create(nombre='Tienda Alfa', codigo='8001', zona=cls.zona)
        cls.empresa = EmpresaContratista.objects.create(nombre='Frío Ejemplo SAS')
        cls.tecnico = usuario('tecnico', Rol.TECNICO)
        cls.otro_tecnico = usuario('otrotec', Rol.TECNICO)
        cls.coordinador = usuario('andres', Rol.COORDINADOR)
        cls.coordinador.zonas.add(cls.zona)
        cls.ajeno = usuario('omel', Rol.COORDINADOR)
        cls.ajeno.zonas.add(cls.otra_zona)
        cls.jefe = usuario('gustavo', Rol.JEFE)
        cls.planeacion = usuario('planea', Rol.PLANEACION)
        cls.contratista = usuario('contra', Rol.CONTRATISTA, empresa=cls.empresa)
        cls.rack = Rack.objects.create(id_qr='RACK-1', tienda=cls.tienda, compresores_media=1)
        cls.planta = PlantaElectrica.objects.create(id_qr='PLANTA-1', tienda=cls.tienda)
        cls.aire = AireAcondicionado.objects.create(tienda=cls.tienda, id_qr='AIRE-1', tipo='mini_split',
                                                    ubicacion='Oficina')
        cls.trampa = TrampaGrasa.objects.create(id_qr='TG-1', tienda=cls.tienda, ubicacion='Cocina')

    # ── Registros cerrados ──
    def reg_rack(self, cerrado=True, **extra):
        return RegistroActividad.objects.create(
            rack=self.rack, tecnico=self.tecnico, tipo_actividad=TipoActividad.CORRECTIVO, hora_inicio=timezone.now(),
            hora_fin=timezone.now() if cerrado else None, cerrado=cerrado, **extra)

    def reg_planta(self, cerrado=True):
        return RegistroPlanta.objects.create(
            planta=self.planta, tecnico=self.tecnico, fecha=timezone.localdate(), cerrado=cerrado,
            hora_fin=timezone.now() if cerrado else None, voltaje_l1l2=220, horas_funcionamiento=12.5)

    def reg_aires(self, cerrado=True):
        visita = VisitaAires.objects.create(tienda=self.tienda, tecnico=self.tecnico, cerrado=cerrado,
                                            hora_fin=timezone.now() if cerrado else None)
        RevisionAire.objects.create(visita=visita, aire=self.aire, revisado=True, datos={'amperaje': 3.5})
        return visita

    def reg_servicio(self, completada=True, contratista=False):
        responsable = {'empresa': self.empresa} if contratista else {'tecnico': self.tecnico}
        orden = servicios.programar_una_vez(tipo=TipoServicio.TRAMPAS, tienda=self.tienda, equipos=[self.trampa],
                                            fecha=timezone.localdate(), usuario=self.jefe, **responsable)
        if completada:
            quien = self.contratista if contratista else self.tecnico
            OrdenServicio.objects.filter(pk=orden.pk).update(
                estado=EstadoOrden.COMPLETADA, iniciada_en=timezone.now(), completada_en=timezone.now(),
                ejecutado_usuario=quien, ejecutado_por=quien.nombre_visible)
            orden.refresh_from_db()
        return orden

    def todos_los_tipos(self):
        return [('operations:pdf_rack', self.reg_rack()), ('operations:pdf_planta', self.reg_planta()),
                ('operations:pdf_aires', self.reg_aires()), ('servicios:pdf', self.reg_servicio())]

    def aceptar(self, *usuarios):
        for u in usuarios:
            services.aceptar(u, documentos.OBLIGATORIOS)


@EXIGIR
class AceptacionTest(Base):

    def url(self, nombre='firmas:aceptar'):
        return reverse(nombre)

    def test_navegar_redirige_y_fetch_pasa(self):
        self.client.force_login(self.tecnico)
        destino = reverse('operations:scanner')
        resp = self.client.get(destino, **NAVEGAR)
        self.assertRedirects(resp, f'{self.url()}?next=%2Fscanner%2F', fetch_redirect_response=False)
        precarga = self.client.get(destino, HTTP_X_SIGMA_PRECARGA='1')
        self.assertEqual(precarga.status_code, 302)
        self.assertEqual(self.client.get(destino, HTTP_ACCEPT='*/*').status_code, 200)
        for nombre in ('firmas:documentos', 'firmas:constancia', 'firmas:aceptar'):
            self.assertEqual(self.client.get(reverse(nombre), **NAVEGAR).status_code, 200, nombre)

    def test_un_envio_en_curso_no_se_pierde(self):
        registro = self.reg_rack(cerrado=False)
        self.client.force_login(self.tecnico)
        cargar_fotos(registro)
        resp = self.client.post(reverse('operations:checkout', args=[registro.pk]),
                                {'observaciones': 'Se guardó'}, **NAVEGAR)
        self.assertRedirects(resp, reverse('firmas:registrar'), fetch_redirect_response=False)
        registro.refresh_from_db()
        self.assertTrue(registro.cerrado)
        self.assertEqual(registro.observaciones, 'Se guardó')
        # Cierre sin aceptación: la firma queda pendiente.
        self.assertFalse(FirmaInforme.objects.exists())
        self.assertIn(registro, services.pendientes_de(self.tecnico)['racks'])

    def test_casillas_sin_marcar_y_obligatorias(self):
        self.client.force_login(self.tecnico)
        html = self.client.get(self.url()).content.decode()
        for tipo in documentos.DOCUMENTOS:
            self.assertIn(f'name="acepto_{tipo}"', html)
        self.assertNotIn('checked', html)
        resp = self.client.post(self.url(), {'acepto_datos': '1'})
        self.assertContains(resp, 'Debes marcar esta casilla', count=1)
        self.assertFalse(Aceptacion.objects.exists())

    def test_la_opcional_no_se_exige(self):
        self.client.force_login(self.tecnico)
        resp = self.client.post(self.url(), {'acepto_datos': '1', 'acepto_condiciones': '1', 'next': '/scanner/'})
        self.assertRedirects(resp, '/scanner/', fetch_redirect_response=False)
        self.assertTrue(services.ha_aceptado(self.tecnico))
        self.assertFalse(services.autoriza_dibujo(self.tecnico))
        aceptacion = Aceptacion.objects.select_related('documento').first()
        self.assertEqual(aceptacion.nombre, 'Tecnico Prueba')
        self.assertEqual(aceptacion.documento.texto, documentos.DOCUMENTOS[aceptacion.documento.tipo].texto)
        self.assertEqual(self.client.get('/scanner/', **NAVEGAR).status_code, 200)

    def test_cambio_de_version_vuelve_a_pedir_solo_lo_que_falta(self):
        services.aceptar(self.tecnico, [documentos.DATOS])
        vieja = VersionDocumento.objects.create(tipo=documentos.CONDICIONES, version='0.9', huella='x', texto='viejo')
        Aceptacion.objects.create(usuario=self.tecnico, documento=vieja, nombre='Tecnico Prueba')
        self.assertEqual(services.faltantes(self.tecnico), [documentos.CONDICIONES])
        self.client.force_login(self.tecnico)
        self.assertEqual(self.client.get('/scanner/', **NAVEGAR).status_code, 302)
        html = self.client.get(self.url()).content.decode()
        self.assertNotIn('name="acepto_datos"', html)
        self.assertIn('name="acepto_condiciones"', html)

    def test_contratista(self):
        self.client.force_login(self.contratista)
        resp = self.client.get(reverse('servicios:mis'), **NAVEGAR)
        self.assertIn(self.url(), resp['Location'])
        self.assertEqual(self.client.get(self.url(), **NAVEGAR).status_code, 200)
        self.client.post(self.url(), {'acepto_datos': '1', 'acepto_condiciones': '1'})
        self.assertEqual(self.client.get(reverse('servicios:mis'), **NAVEGAR).status_code, 200)
        self.assertEqual(self.client.get(reverse('firmas:mi_firma'), **NAVEGAR).status_code, 200)

    def test_next_inseguro(self):
        self.client.force_login(self.tecnico)
        resp = self.client.post(self.url(), {'acepto_datos': '1', 'acepto_condiciones': '1',
                                             'next': 'https://malo.example.com/'})
        self.assertRedirects(resp, '/scanner/', fetch_redirect_response=False)

    def test_textos_publicos_y_enlace_en_el_ingreso(self):
        resp = self.client.get(reverse('firmas:documentos'))
        for doc in documentos.DOCUMENTOS.values():
            self.assertContains(resp, doc.titulo)
        self.assertContains(self.client.get(reverse('users:login')), reverse('firmas:documentos'))

    def test_constancia(self):
        self.client.force_login(self.tecnico)
        self.aceptar(self.tecnico)
        resp = self.client.get(reverse('firmas:constancia'))
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        texto = texto_pdf(resp.content)
        self.assertIn('Tecnico Prueba', texto)
        self.assertIn('habeasdata@olimpica.com.co', texto)
        self.assertIn(documentos.DOCUMENTOS['datos'].huella[:20], texto.replace(' ', ''))
        self.client.logout()
        self.assertEqual(self.client.get(reverse('firmas:constancia')).status_code, 302)


class DibujoTest(Base):

    def test_exige_autorizacion(self):
        with self.assertRaises(ValidationError):
            services.guardar_dibujo(self.tecnico, dibujo())

    def test_guarda_recortado_y_reemplaza(self):
        services.aceptar(self.tecnico, [documentos.DIBUJO])
        primera = services.guardar_dibujo(self.tecnico, dibujo(ancho=1800, alto=900))
        self.assertLessEqual(primera.ancho, 600)
        self.assertLessEqual(primera.alto, 240)
        imagen = Image.open(io.BytesIO(bytes(primera.imagen)))
        self.assertEqual(imagen.format, 'PNG')
        self.assertEqual(imagen.convert('L').getpixel((0, 0)), 255)
        services.guardar_dibujo(self.tecnico, dibujo())
        self.assertEqual(FirmaDibujada.objects.count(), 1)

    def test_rechaza_invalidos(self):
        services.aceptar(self.tecnico, [documentos.DIBUJO])
        malos = ['', 'hola', 'data:image/png;base64,@@@', 'data:image/png;base64,aG9sYQ==', dibujo(trazo=False),
                 dibujo(formato='JPEG'), dibujo(ancho=2100), 'data:image/png;base64,' + 'A' * 600000]
        for data_url in malos:
            with self.subTest(data_url=data_url[:40]), self.assertRaises(ValidationError):
                services.guardar_dibujo(self.tecnico, data_url)
        self.assertFalse(FirmaDibujada.objects.exists())

    def test_retirar_sin_uso_borra_y_con_uso_conserva(self):
        self.aceptar(self.tecnico)
        services.aceptar(self.tecnico, [documentos.DIBUJO])
        services.guardar_dibujo(self.tecnico, dibujo())
        services.retirar_dibujo(self.tecnico)
        self.assertFalse(FirmaDibujada.objects.exists())
        self.assertFalse(services.autoriza_dibujo(self.tecnico))
        services.aceptar(self.tecnico, [documentos.DIBUJO])
        services.guardar_dibujo(self.tecnico, dibujo())
        firma = services.firmar(self.reg_rack(), self.tecnico, Metodo.SESION)
        self.assertIsNotNone(firma.dibujo)
        services.retirar_dibujo(self.tecnico)
        self.assertFalse(FirmaDibujada.objects.get().activa)
        self.assertEqual(services.cajas_pdf(self.reg_rack())[0]['firmada'], False)
        self.assertIn('imagen', services.cajas_pdf(firma.registro_rack)[0])

    def test_mi_firma_y_su_imagen(self):
        self.client.force_login(self.tecnico)
        url = reverse('firmas:mi_firma')
        self.client.post(url, {'accion': 'autorizar'})
        self.assertFalse(services.autoriza_dibujo(self.tecnico))
        self.client.post(url, {'accion': 'autorizar', 'acepto_dibujo': '1'})
        self.client.post(url, {'accion': 'guardar', 'dibujo': dibujo()})
        self.assertContains(self.client.get(url), 'Quitar mi firma dibujada')
        resp = self.client.get(reverse('firmas:imagen'))
        self.assertEqual(resp['Content-Type'], 'image/png')
        self.assertEqual(resp['Cache-Control'], 'private, no-store')
        self.client.force_login(self.otro_tecnico)
        self.assertEqual(self.client.get(reverse('firmas:imagen')).status_code, 404)
        self.client.force_login(self.tecnico)
        self.client.post(url, {'accion': 'quitar'})
        self.assertEqual(self.client.get(reverse('firmas:imagen')).status_code, 404)


class FirmarTest(Base):

    def setUp(self):
        self.aceptar(self.tecnico, self.coordinador, self.jefe, self.ajeno, self.contratista, self.otro_tecnico)

    def test_cada_papel_en_cada_tipo(self):
        for _, registro in self.todos_los_tipos():
            for usuario, papel, cargo in ((self.tecnico, 'ejecuta', 'Técnico'),
                                          (self.coordinador, 'coordinador', 'Coordinador · Sur-CEDI'),
                                          (self.jefe, 'jefe', 'Jefe de Mantenimiento')):
                firma = services.firmar(registro, usuario, Metodo.CONTRASENA)
                self.assertEqual((firma.papel, firma.cargo, firma.usuario), (papel, cargo, usuario))
                self.assertEqual(services.firmar(registro, usuario, Metodo.CONTRASENA).pk, firma.pk)
            self.assertEqual(registro.firmas.count(), 3)
        with self.assertRaises(ProtectedError):
            registro.delete()

    def test_contratista(self):
        firma = services.firmar(self.reg_servicio(contratista=True), self.contratista, Metodo.SESION)
        self.assertEqual(firma.cargo, f'Contratista · {self.empresa.nombre}')

    def test_no_autorizados(self):
        registro = self.reg_rack()
        for usuario in (self.otro_tecnico, self.ajeno, self.planeacion, self.contratista):
            with self.subTest(usuario=usuario.username):
                self.assertIsNone(services.papel_de(usuario, registro))
                with self.assertRaises(ValidationError):
                    services.firmar(registro, usuario, Metodo.CONTRASENA)

    def test_encargado_manda_y_debe_ver_la_zona(self):
        self.zona.encargado = self.ajeno  # sus zonas no incluyen esta
        self.zona.save()
        registro = self.reg_rack()
        self.assertEqual(services.coordinador_de(self.tienda), self.ajeno)
        self.assertIsNone(services.papel_de(self.ajeno, registro))
        self.assertIsNone(services.papel_de(self.coordinador, registro))
        self.ajeno.zonas.add(self.zona)
        del self.ajeno._zonas_visibles
        self.assertEqual(services.papel_de(self.ajeno, registro), 'coordinador')

    def test_sin_coordinador_o_con_dos_jefes(self):
        self.ajeno.zonas.add(self.zona)
        self.assertIsNone(services.coordinador_de(self.tienda))
        User.objects.create_user(username='jefe2', password='x', rol=Rol.JEFE)
        self.assertIsNone(services.jefe())
        cajas = services.cajas_pdf(self.reg_rack())
        self.assertEqual([c['nombre'] for c in cajas[1:]], ['Sin coordinador asignado', 'Sin jefe asignado'])

    def test_no_cerrado_ni_externo(self):
        externa = self.reg_servicio()
        OrdenServicio.objects.filter(pk=externa.pk).update(fecha_realizada=timezone.localdate())
        externa.refresh_from_db()
        for registro in (self.reg_rack(cerrado=False), self.reg_planta(cerrado=False), externa):
            with self.assertRaisesMessage(ValidationError, 'no está cerrado'):
                services.firmar(registro, self.jefe, Metodo.CONTRASENA)

    def test_huella(self):
        for _, registro in self.todos_los_tipos():
            antes = services.huella(registro)
            registro.save()
            self.assertEqual(services.huella(registro), antes)
            registro.observaciones = 'Cambiada después'
            registro.save()
            self.assertNotEqual(services.huella(registro), antes)

    def test_la_programacion_no_altera(self):
        orden = self.reg_servicio()
        firma = services.firmar(orden, self.tecnico, Metodo.SESION)
        OrdenServicio.objects.filter(pk=orden.pk).update(
            notas='Reprogramada', veces_reprogramada=2, reemplazada=True, fecha_programada=timezone.localdate())
        self.assertEqual(services.huella(orden), firma.huella)

    def test_huella_incluye_fotos(self):
        registro = self.reg_rack(cerrado=False)
        antes = services.huella(registro)
        cargar_fotos(registro)
        self.assertNotEqual(services.huella(registro), antes)

    def test_listado_y_pendientes(self):
        filas = [self.reg_rack(), self.reg_planta(), self.reg_aires(), self.reg_servicio(), self.reg_rack(cerrado=False)]
        services.firmar(filas[0], self.tecnico, Metodo.SESION)
        with self.assertNumQueries(13):  # por tipo, no por fila
            services.marcar_firmas(filas, self.coordinador)
        self.assertEqual([f.tipo_informe for f in filas], ['rack', 'planta', 'aires', 'servicio', 'rack'])
        self.assertEqual([f.puedo_firmar for f in filas], [True, True, True, True, False])
        self.assertEqual([e['firmada'] for e in filas[0].firmas_estado], [True, False, False])
        self.assertEqual(filas[0].firmas_estado[1]['nombre'], 'Andres Prueba')
        self.assertEqual(filas[4].firmas_estado, [])
        services.marcar_firmas(filas, self.tecnico)
        self.assertEqual([f.puedo_firmar for f in filas], [False, True, True, True, False])
        for usuario, esperado in ((self.coordinador, [1, 1, 1, 1]), (self.jefe, [1, 1, 1, 1]),
                                  (self.tecnico, [0, 1, 1, 1]), (self.ajeno, [0, 0, 0, 0]),
                                  (self.planeacion, [0, 0, 0, 0])):
            p = services.pendientes_de(usuario)
            self.assertEqual([p[k].count() for k in ('racks', 'plantas', 'aires', 'servicios')], esperado,
                             usuario.username)


class FirmarPorWebTest(Base):

    def setUp(self):
        self.aceptar(self.tecnico, self.jefe, self.coordinador)
        self.registro = self.reg_rack()
        self.url = reverse('firmas:firmar')

    def enviar(self, informes, clave='clave-segura', **extra):
        return self.client.post(self.url, {'informe': informes, 'password': clave, **extra},
                                HTTP_X_REQUESTED_WITH='fetch')

    def test_firma_varios_sin_revelar_ajenos(self):
        self.client.force_login(self.coordinador)
        planta = self.reg_planta(cerrado=False)
        datos = self.enviar([f'rack:{self.registro.pk}', 'rack:999', 'camion:1', f'planta:{planta.pk}']).json()
        self.assertEqual(datos['firmados'], [f'rack:{self.registro.pk}'])
        self.assertEqual([n['motivo'] for n in datos['no_firmados']][:2], ['no te corresponde firmarlo'] * 2)
        self.assertIn('no está cerrado', datos['no_firmados'][2]['motivo'])
        self.assertEqual(FirmaInforme.objects.get().metodo, 'contrasena')
        self.client.force_login(self.otro_tecnico)
        self.aceptar(self.otro_tecnico)
        datos = self.enviar([f'rack:{self.registro.pk}', 'rack:999']).json()
        self.assertEqual({n['motivo'] for n in datos['no_firmados']}, {'no te corresponde firmarlo'})

    def test_sin_fetch_redirige_a_next_seguro(self):
        self.client.force_login(self.jefe)
        datos = {'informe': f'rack:{self.registro.pk}', 'password': 'clave-segura'}
        resp = self.client.post(self.url, {**datos, 'next': '/reportes/'})
        self.assertRedirects(resp, '/reportes/', fetch_redirect_response=False)
        resp = self.client.post(self.url, {**datos, 'next': 'https://malo.example.com/'})
        self.assertRedirects(resp, reverse('firmas:mi_firma'), fetch_redirect_response=False)
        self.assertEqual(FirmaInforme.objects.count(), 1)

    def test_a_la_quinta_mala_cierra_la_sesion(self):
        self.client.force_login(self.jefe)
        for _ in range(4):
            resp = self.enviar([f'rack:{self.registro.pk}'], clave='mala')
            self.assertEqual(resp.status_code, 400)
            self.assertIn('Contraseña incorrecta', resp.json()['error'])
        resp = self.client.post(self.url, {'informe': f'rack:{self.registro.pk}', 'password': 'mala'})
        self.assertRedirects(resp, reverse('users:login'), fetch_redirect_response=False)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertFalse(FirmaInforme.objects.exists())

    def test_permisos(self):
        self.assertEqual(self.client.post(self.url, {}).status_code, 302)
        self.client.force_login(self.jefe)
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_mi_firma_lista_lo_pendiente(self):
        self.client.force_login(self.tecnico)
        self.reg_planta(), self.reg_aires(), self.reg_servicio()
        resp = self.client.get(reverse('firmas:mi_firma'))
        for tipo in ('rack', 'planta', 'aires', 'servicio'):
            self.assertContains(resp, f'value="{tipo}:')


class CierreTest(Base):

    def setUp(self):
        self.client.force_login(self.tecnico)
        self.aceptar(self.tecnico)
        services.aceptar(self.tecnico, [documentos.DIBUJO])
        services.guardar_dibujo(self.tecnico, dibujo())

    def assert_firmado(self, registro):
        firma = registro.firmas.get()
        self.assertEqual((firma.papel, firma.metodo, firma.usuario), ('ejecuta', 'sesion', self.tecnico))
        self.assertEqual(firma.huella, services.huella(registro))

    def test_rack(self):
        registro = self.reg_rack(cerrado=False)
        cargar_fotos(registro)
        url = reverse('operations:checkout', args=[registro.pk])
        self.assertContains(self.client.get(url), 'firmas este informe como Tecnico Prueba')
        self.client.post(url, {'observaciones': 'Listo'})
        self.assert_firmado(registro)

    def test_planta(self):
        registro = self.reg_planta(cerrado=False)
        cargar_fotos(registro)
        url = reverse('operations:revision_planta', args=[registro.pk])
        self.assertContains(self.client.get(url), 'firmas este informe como')
        self.client.post(url, {'voltaje_l1l2': '220.456', 'observaciones': 'Listo'})
        registro.refresh_from_db()
        self.assertTrue(registro.cerrado)
        self.assert_firmado(registro)

    def test_aires(self):
        visita = self.reg_aires(cerrado=False)
        url = reverse('operations:visita_aires', args=[visita.pk])
        self.assertContains(self.client.get(url), 'firmas este informe como')
        cargar_fotos(visita)
        revision = visita.revisiones.get()
        self.client.post(url, {f'a{revision.pk}-estado': 'no', f'a{revision.pk}-motivo': 'Local cerrado',
                               'accion': 'finalizar'})
        visita.refresh_from_db()
        self.assertTrue(visita.cerrado)
        self.assert_firmado(visita)

    def test_servicio(self):
        orden = self.reg_servicio(completada=False)
        servicios.iniciar(orden, self.tecnico)
        cargar_fotos(orden)
        url = reverse('servicios:informe', args=[orden.pk])
        self.assertContains(self.client.get(url), 'firmas este informe como')
        item = orden.items.get()
        p = f'i{item.pk}-'
        self.client.post(url, {
            p + 'hecho': 'si', p + 'nivel': 'alto', p + 'metodo': 'manual', p + 'volumen': '12', p + 'tapa': 'bueno',
            p + 'rejillas': 'bueno', p + 'tuberias': 'bueno', p + 'flujo': 'correcta',
            'g-ejecutado_por': 'Persona', 'accion': 'finalizar'})
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrden.COMPLETADA)
        self.assert_firmado(orden)


class RegistrarAlCerrarTest(Base):
    """Sin firma registrada el informe se cierra igual y la app lleva a registrarla."""

    url = reverse_lazy('firmas:registrar')

    def setUp(self):
        self.client.force_login(self.tecnico)
        self.aceptar(self.tecnico)

    def cerrar_rack(self):
        registro = self.reg_rack(cerrado=False)
        cargar_fotos(registro)
        resp = self.client.post(reverse('operations:checkout', args=[registro.pk]), {'observaciones': 'Listo'})
        return registro, resp

    def cerrar_planta(self):
        registro = self.reg_planta(cerrado=False)
        cargar_fotos(registro)
        resp = self.client.post(reverse('operations:revision_planta', args=[registro.pk]), {'observaciones': 'Listo'})
        return registro, resp

    def cerrar_aires(self):
        visita = self.reg_aires(cerrado=False)
        cargar_fotos(visita)
        revision = visita.revisiones.get()
        resp = self.client.post(reverse('operations:visita_aires', args=[visita.pk]), {
            f'a{revision.pk}-estado': 'no', f'a{revision.pk}-motivo': 'Local cerrado', 'accion': 'finalizar'})
        return visita, resp

    def cerrar_servicio(self, contratista=False):
        orden = self.reg_servicio(completada=False, contratista=contratista)
        servicios.iniciar(orden, self.contratista if contratista else self.tecnico)
        cargar_fotos(orden)
        p = f'i{orden.items.get().pk}-'
        resp = self.client.post(reverse('servicios:informe', args=[orden.pk]), {
            p + 'hecho': 'si', p + 'nivel': 'alto', p + 'metodo': 'manual', p + 'volumen': '12', p + 'tapa': 'bueno',
            p + 'rejillas': 'bueno', p + 'tuberias': 'bueno', p + 'flujo': 'correcta',
            'g-ejecutado_por': 'Persona', 'accion': 'finalizar'})
        return orden, resp

    def assert_pide_firma(self, resp, registro):
        self.assertRedirects(resp, self.url, fetch_redirect_response=False)
        registro.refresh_from_db()
        self.assertTrue(services.cerrado(registro))
        self.assertFalse(registro.firmas.exists())

    def test_los_cuatro_cierres_quedan_sin_firma_y_piden_registrarla(self):
        casos = ((self.cerrar_rack, 'rack', 'operations:pdf_rack'),
                 (self.cerrar_planta, 'planta', 'operations:pdf_planta'),
                 (self.cerrar_aires, 'aires', 'operations:pdf_aires'),
                 (self.cerrar_servicio, 'servicio', 'servicios:orden'))
        for cerrar, tipo, destino in casos:
            with self.subTest(tipo=tipo):
                registro, resp = cerrar()
                self.assert_pide_firma(resp, registro)
                self.assertEqual(self.client.session['firma_cierre'], {
                    'informe': f'{tipo}:{registro.pk}', 'destino': reverse(destino, args=[registro.pk])})

    def test_guardar_dibuja_firma_ese_informe_y_el_siguiente_va_solo(self):
        otro = self.reg_rack()  # anterior: no se toca
        registro, _ = self.cerrar_planta()
        html = self.client.get(self.url).content.decode()
        for esperado in ('Registra tu firma', 'Leer la autorización', 'name="acepto_dibujo"', 'id="lienzo"',
                         'Firmar solo con mi nombre'):
            self.assertIn(esperado, html)
        resp = self.client.post(self.url, {'accion': 'guardar', 'acepto_dibujo': '1', 'dibujo': dibujo()})
        self.assertRedirects(resp, reverse('operations:pdf_planta', args=[registro.pk]),
                             fetch_redirect_response=False)
        firma = FirmaInforme.objects.get()
        self.assertEqual((firma.registro_planta, firma.metodo), (registro, 'sesion'))
        self.assertIsNotNone(firma.dibujo)
        self.assertFalse(otro.firmas.exists())
        self.assertNotIn('firma_cierre', self.client.session)

        siguiente, resp = self.cerrar_rack()
        self.assertEqual(resp.status_code, 200)
        self.assertIsNotNone(siguiente.firmas.get().dibujo)

    def test_con_dibujo_vigente_solo_el_boton(self):
        registro, _ = self.cerrar_rack()
        services.aceptar(self.tecnico, [documentos.DIBUJO])
        services.guardar_dibujo(self.tecnico, dibujo())
        html = self.client.get(self.url).content.decode()
        self.assertIn('Firmar informe', html)
        self.assertNotIn('id="lienzo"', html)
        self.client.post(self.url, {'accion': 'firmar'})
        self.assertIsNotNone(registro.firmas.get().dibujo)

    def test_solo_con_mi_nombre(self):
        registro, _ = self.cerrar_rack()
        resp = self.client.post(self.url, {'accion': 'firmar'})
        self.assertRedirects(resp, reverse('operations:pdf_rack', args=[registro.pk]),
                             fetch_redirect_response=False)
        self.assertIsNone(registro.firmas.get().dibujo)
        self.assertFalse(services.autoriza_dibujo(self.tecnico))
        self.assertFalse(FirmaDibujada.objects.exists())

    def test_sin_casilla_o_sin_trazo_no_queda_nada(self):
        registro, _ = self.cerrar_rack()
        for datos, mensaje in (({'dibujo': dibujo()}, 'Marca la casilla'),
                               ({'acepto_dibujo': '1', 'dibujo': dibujo(trazo=False)}, 'en blanco')):
            resp = self.client.post(self.url, {'accion': 'guardar', **datos}, follow=True)
            self.assertContains(resp, mensaje)
            self.assertFalse(services.autoriza_dibujo(self.tecnico))
            self.assertFalse(FirmaDibujada.objects.exists())
            self.assertFalse(registro.firmas.exists())
        self.assertIn('firma_cierre', self.client.session)

    def test_sin_terminos_pasa_por_aceptar_y_vuelve(self):
        Aceptacion.objects.all().delete()
        registro, resp = self.cerrar_rack()
        self.assert_pide_firma(resp, registro)
        aceptar = f"{reverse('firmas:aceptar')}?next=%2Fmi-firma%2Fregistrar%2F"
        for resp in (self.client.get(self.url), self.client.post(self.url, {'accion': 'firmar'})):
            self.assertRedirects(resp, aceptar, fetch_redirect_response=False)
        self.assertFalse(registro.firmas.exists())
        resp = self.client.post(reverse('firmas:aceptar'), {
            'acepto_datos': '1', 'acepto_condiciones': '1', 'next': str(self.url)})
        self.assertRedirects(resp, self.url, fetch_redirect_response=False)
        self.client.post(self.url, {'accion': 'firmar'})
        self.assertEqual(registro.firmas.get().papel, 'ejecuta')

    def test_sin_dato_en_sesion_no_firma_nada(self):
        registro = self.reg_rack()
        resp = self.client.post(f'{self.url}?informe=rack:{registro.pk}',
                                {'accion': 'firmar', 'informe': f'rack:{registro.pk}'})
        self.assertRedirects(resp, reverse('firmas:mi_firma'), fetch_redirect_response=False)
        self.assertFalse(FirmaInforme.objects.exists())

    def test_informe_ajeno_o_inexistente(self):
        ajeno = self.reg_rack()
        for usuario, informe in ((self.otro_tecnico, f'rack:{ajeno.pk}'), (self.jefe, f'rack:{ajeno.pk}'),
                                 (self.tecnico, 'rack:999')):
            with self.subTest(usuario=usuario.username, informe=informe):
                self.client.force_login(usuario)
                self.aceptar(usuario)
                sesion = self.client.session
                sesion['firma_cierre'] = {'informe': informe, 'destino': '/scanner/'}
                sesion.save()
                resp = self.client.post(self.url, {'accion': 'firmar'})
                self.assertRedirects(resp, reverse('firmas:mi_firma'), fetch_redirect_response=False)
                self.assertNotIn('firma_cierre', self.client.session)
        self.assertFalse(FirmaInforme.objects.exists())

    def test_contratista(self):
        self.client.force_login(self.contratista)
        self.aceptar(self.contratista)
        orden, resp = self.cerrar_servicio(contratista=True)
        self.assert_pide_firma(resp, orden)
        self.assertContains(self.client.get(self.url), 'Registra tu firma')
        resp = self.client.post(self.url, {'accion': 'guardar', 'acepto_dibujo': '1', 'dibujo': dibujo()})
        self.assertRedirects(resp, reverse('servicios:orden', args=[orden.pk]), fetch_redirect_response=False)
        self.assertIsNotNone(orden.firmas.get().dibujo)

    def test_duracion_corta_se_avisa_al_pedir_la_firma(self):
        _, resp = self.cerrar_rack()
        self.assertContains(self.client.get(resp['Location']), 'La duración fue muy corta')

    def test_aviso_al_finalizar(self):
        registro = self.reg_rack(cerrado=False)
        self.assertContains(self.client.get(reverse('operations:checkout', args=[registro.pk])),
                            'te pediremos registrar tu firma')


class PdfTest(Base):

    def test_los_cuatro_informes(self):
        self.aceptar(self.tecnico, self.coordinador)
        services.aceptar(self.tecnico, [documentos.DIBUJO])
        services.guardar_dibujo(self.tecnico, dibujo())
        self.client.force_login(self.jefe)
        for url, registro in self.todos_los_tipos():
            with self.subTest(url=url):
                ruta = reverse(url, args=[registro.pk])
                texto = texto_pdf(self.client.get(ruta).content)
                for esperado in ('Pendiente de firma', 'Tecnico Prueba', 'Andres Prueba', 'Gustavo Prueba',
                                 'Técnico responsable', 'Coordinador de Mantenimiento', 'Jefe de Mantenimiento'):
                    self.assertIn(esperado, texto)
                self.assertNotIn('Firmado electrónicamente', texto)
                firma = services.firmar(registro, self.tecnico, Metodo.SESION)
                services.firmar(registro, self.coordinador, Metodo.CONTRASENA)
                resp = self.client.get(ruta)
                texto = texto_pdf(resp.content)
                self.assertIn('Firmado electrónicamente el', texto)
                self.assertIn(firma.huella[:12], texto)
                self.assertNotIn('cambió después', texto)
                self.assertTrue(resp['Content-Disposition'].startswith('inline; filename='))
                bajado = self.client.get(ruta, {'descargar': '1'})['Content-Disposition']
                self.assertEqual(bajado, resp['Content-Disposition'].replace('inline', 'attachment'))
                registro.observaciones = 'Editada después de firmar'
                registro.save()
                self.assertIn('El informe cambió después de esta firma', texto_pdf(self.client.get(ruta).content))

    def test_contratista_sin_firmar(self):
        self.client.force_login(self.jefe)
        orden = self.reg_servicio(contratista=True)
        texto = texto_pdf(self.client.get(reverse('servicios:pdf', args=[orden.pk])).content)
        self.assertIn('Contratista responsable', texto)


class InformesAnterioresTest(Base):
    """Lo finalizado antes de FIRMAS_DESDE ni pide firma ni la acepta."""

    def setUp(self):
        self.aceptar(self.tecnico, self.coordinador, self.jefe)
        self.antes = timezone.make_aware(datetime.combine(settings.FIRMAS_DESDE, time.min)) - timedelta(minutes=1)
        self.registros = [r for _, r in self.todos_los_tipos()]

    def _envejecer(self, momento):
        for r in self.registros:
            campo = 'completada_en' if isinstance(r, OrdenServicio) else 'hora_fin'
            type(r).objects.filter(pk=r.pk).update(**{campo: momento})
            r.refresh_from_db()

    def _pendientes(self, usuario):
        return sum(qs.count() for qs in services.pendientes_de(usuario).values())

    def test_no_se_piden_ni_se_aceptan(self):
        self._envejecer(self.antes)
        for usuario in (self.tecnico, self.coordinador, self.jefe):
            self.assertEqual(self._pendientes(usuario), 0)
            for fila in services.marcar_firmas(self.registros, usuario):
                self.assertFalse(fila.puedo_firmar)
                self.assertEqual(fila.firmas_estado, [])
        for r in self.registros:
            with self.assertRaises(ValidationError):
                services.firmar(r, self.jefe, Metodo.CONTRASENA)
        self.assertFalse(FirmaInforme.objects.exists())

    def test_el_primer_minuto_del_dia_ya_cuenta(self):
        self._envejecer(self.antes + timedelta(minutes=1))
        for usuario in (self.tecnico, self.coordinador, self.jefe):
            self.assertEqual(self._pendientes(usuario), 4)

    def test_pdf_sin_pendientes_y_conserva_lo_ya_firmado(self):
        services.firmar(self.registros[0], self.jefe, Metodo.CONTRASENA)
        self._envejecer(self.antes)
        self.client.force_login(self.jefe)
        rutas = ('operations:pdf_rack', 'operations:pdf_planta', 'operations:pdf_aires', 'servicios:pdf')
        for ruta, r in zip(rutas, self.registros):
            texto = texto_pdf(self.client.get(reverse(ruta, args=[r.pk])).content)
            self.assertNotIn('Pendiente de firma', texto)
            self.assertIn('Coordinador de Mantenimiento', texto)
        fila = services.marcar_firmas(self.registros[:1], self.jefe)[0]
        self.assertEqual([m['papel'] for m in fila.firmas_estado], ['jefe'])
