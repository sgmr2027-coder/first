import io

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from pypdf import PdfReader

from inventory.models import PlantaElectrica, Rack, RegistroPlanta, Tienda
from operations import fotos
from operations.models import FotoIntervencion, MomentoFoto, RegistroActividad, TipoActividad
from users.models import Rol


def imagen(ancho=800, alto=600, formato='JPEG', modo='RGB', color=(30, 90, 160), nombre='foto.jpg', exif=None):
    datos = io.BytesIO()
    extra = {'exif': exif} if exif else {}
    Image.new(modo, (ancho, alto), color).save(datos, formato, **extra)
    return SimpleUploadedFile(nombre, datos.getvalue(), content_type='image/jpeg')


# El certificado de disposición solo existe en los servicios (aceite y trampas):
# en los informes de equipos no debe aparecer.
# Tampoco las secciones de los correctivos.
MOMENTOS = [m for m in MomentoFoto if m not in (MomentoFoto.CERTIFICADO, *fotos.DE_CORRECTIVO)]
MAXIMOS_DE_EQUIPOS = {m: fotos.MAXIMOS[m] for m in MOMENTOS}

class FotosBase(TestCase):
    def setUp(self):
        crear = get_user_model().objects.create_user
        self.tecnico = crear(username='tec', password='x', rol=Rol.TECNICO)
        self.otro = crear(username='otro', password='x', rol=Rol.TECNICO)
        self.coordinador = crear(username='coord', password='x', rol=Rol.COORDINADOR)
        tienda = Tienda.objects.create(nombre='Tienda A', codigo='A')
        rack = Rack.objects.create(id_qr='RACK-001', tienda=tienda, compresores_media=2)
        planta = PlantaElectrica.objects.create(id_qr='PLANTA-001', tienda=tienda)
        self.rack = RegistroActividad.objects.create(
            rack=rack, tecnico=self.tecnico, tipo_actividad=TipoActividad.CORRECTIVO, hora_inicio=timezone.now(),
        )
        self.planta = RegistroPlanta.objects.create(planta=planta, tecnico=self.tecnico, fecha=timezone.localdate())
        self.client.force_login(self.tecnico)

    def subir(self, registro=None, momento='antes', tipo='rack', archivo=None):
        registro = registro or self.rack
        return self.client.post(
            reverse('operations:subir_foto', args=[tipo, registro.pk]),
            {'momento': momento, 'foto': archivo or imagen()},
        )


class SubirFotoTest(FotosBase):
    def test_sube_en_rack_y_en_planta(self):
        for tipo, registro in (('rack', self.rack), ('planta', self.planta)):
            resp = self.subir(registro, 'orden', tipo)
            self.assertEqual(resp.status_code, 200)
            datos = resp.json()
            self.assertTrue(datos['ok'])
            foto = registro.fotos.get()
            self.assertEqual(foto.momento, MomentoFoto.ORDEN)
            self.assertEqual(foto.tamano, len(bytes(foto.imagen)))
            self.assertEqual(datos['url'], reverse('operations:foto', args=[foto.pk]))
            self.assertEqual(datos['url_eliminar'], reverse('operations:eliminar_foto', args=[foto.pk]))

    def test_redimensiona_orienta_y_elimina_exif(self):
        exif = Image.Exif()
        exif[0x0112] = 6                       # girada 90°
        exif[0x010F] = 'Telefono'
        exif[0x8825] = {1: 'N', 2: (4.0, 36.0, 0.0)}  # GPS
        self.subir(archivo=imagen(3000, 2000, exif=exif.tobytes()))
        foto = self.rack.fotos.get()
        self.assertEqual((foto.ancho, foto.alto), (853, 1280))
        guardada = Image.open(io.BytesIO(bytes(foto.imagen)))
        self.assertEqual(guardada.format, 'JPEG')
        self.assertEqual(guardada.size, (853, 1280))
        self.assertEqual(dict(guardada.getexif()), {})
        self.assertNotIn('exif', guardada.info)

    def test_la_orden_se_guarda_mas_grande(self):
        self.subir(momento='orden', archivo=imagen(3000, 2000))
        self.assertEqual(self.rack.fotos.get().ancho, 1600)

    def test_png_transparente_queda_sobre_blanco(self):
        self.subir(archivo=imagen(50, 50, 'PNG', 'RGBA', (0, 0, 0, 0), 'a.png'))
        guardada = Image.open(io.BytesIO(bytes(self.rack.fotos.get().imagen)))
        self.assertEqual(guardada.mode, 'RGB')
        self.assertGreater(min(guardada.getpixel((10, 10))), 250)

    def assert_rechazo(self, resp, texto):
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(resp.json()['ok'])
        self.assertIn(texto, resp.json()['error'])

    def test_rechaza_archivos_que_no_sirven(self):
        texto = SimpleUploadedFile('a.jpg', b'esto no es una foto', content_type='image/jpeg')
        self.assert_rechazo(self.subir(archivo=texto), 'no es una foto válida')
        self.assert_rechazo(self.subir(archivo=imagen(formato='GIF')), 'no es una foto válida')
        pesado = SimpleUploadedFile('a.jpg', b'0' * (fotos.PESO_MAXIMO + 1))
        self.assert_rechazo(self.subir(archivo=pesado), '12 MB')
        gigante = imagen(8000, 7000, 'PNG', '1', 0, 'g.png')
        self.assert_rechazo(self.subir(archivo=gigante), 'píxeles')
        self.assertEqual(FotoIntervencion.objects.count(), 0)

    def test_rechaza_momento_invalido_y_falta_de_archivo(self):
        self.assert_rechazo(self.subir(momento='luego'), 'Sección')
        resp = self.client.post(reverse('operations:subir_foto', args=['rack', self.rack.pk]), {'momento': 'antes'})
        self.assert_rechazo(resp, 'ninguna foto')

    def test_tipo_desconocido(self):
        self.assertEqual(self.subir(tipo='camion').status_code, 404)

    def test_maximo_por_seccion(self):
        for momento, maximo in MAXIMOS_DE_EQUIPOS.items():
            for _ in range(maximo):
                self.assertEqual(self.subir(momento=momento.value).status_code, 200)
            self.assert_rechazo(self.subir(momento=momento.value), f'máximo {maximo}')
        self.assertEqual(self.rack.fotos.count(), 10)

    def test_registro_ajeno(self):
        self.client.force_login(self.otro)
        self.assertEqual(self.subir().status_code, 404)
        self.client.force_login(self.coordinador)
        self.assertEqual(self.subir().status_code, 302)
        self.assertEqual(FotoIntervencion.objects.count(), 0)

    def test_registro_cerrado(self):
        self.rack.marcar_cerrado()
        self.assertEqual(self.subir().status_code, 404)
        self.assertEqual(FotoIntervencion.objects.count(), 0)

    def test_el_bloqueo_no_une_tablas(self):
        for modelo, pk in ((RegistroActividad, self.rack.pk), (RegistroPlanta, self.planta.pk)):
            consulta = fotos._bloqueo(modelo, pk)
            self.assertTrue(consulta.query.select_for_update)
            self.assertEqual(consulta.query.order_by, ('pk',))
            self.assertNotIn('JOIN', str(consulta.query))


class VerYEliminarTest(FotosBase):
    def setUp(self):
        super().setUp()
        self.subir()
        self.foto = self.rack.fotos.get()
        self.url = reverse('operations:foto', args=[self.foto.pk])
        self.url_eliminar = reverse('operations:eliminar_foto', args=[self.foto.pk])

    def test_dueno_y_coordinador_la_ven(self):
        for usuario in (self.tecnico, self.coordinador):
            self.client.force_login(usuario)
            resp = self.client.get(self.url)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp['Content-Type'], 'image/jpeg')
            self.assertEqual(resp['Cache-Control'], 'private')
            self.assertEqual(resp['X-Content-Type-Options'], 'nosniff')
            self.assertEqual(resp.content, bytes(self.foto.imagen))

    def test_otro_tecnico_y_anonimo_no(self):
        self.client.force_login(self.otro)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_elimina_el_dueno(self):
        resp = self.client.post(self.url_eliminar)
        self.assertEqual(resp.json(), {'ok': True})
        self.assertEqual(FotoIntervencion.objects.count(), 0)

    def test_no_elimina_otro_ni_con_get(self):
        self.assertEqual(self.client.get(self.url_eliminar).status_code, 405)
        self.client.force_login(self.otro)
        self.assertEqual(self.client.post(self.url_eliminar).status_code, 404)
        self.assertEqual(FotoIntervencion.objects.count(), 1)

    def test_no_elimina_con_registro_cerrado(self):
        self.rack.marcar_cerrado()
        self.assertEqual(self.client.post(self.url_eliminar).status_code, 404)
        self.assertEqual(FotoIntervencion.objects.count(), 1)


class PaginasTest(FotosBase):
    def assert_secciones(self, url, esperadas):
        html = self.client.get(url).content.decode()
        for momento in MomentoFoto:
            marca = f'data-momento="{momento.value}"'
            (self.assertIn if momento in esperadas else self.assertNotIn)(marca, html)
        self.assertIn('js/fotos.js', html)
        return html

    def test_secciones_de_cada_pagina(self):
        self.assert_secciones(reverse('operations:checkin', args=[self.rack.pk]), [MomentoFoto.ANTES])
        self.assert_secciones(reverse('operations:checkout', args=[self.rack.pk]), MOMENTOS)
        self.assert_secciones(reverse('operations:revision_planta', args=[self.planta.pk]), MOMENTOS)

    def test_las_fotos_subidas_aparecen_al_recargar(self):
        self.subir(momento='despues')
        url = reverse('operations:foto', args=[self.rack.fotos.get().pk])
        html = self.assert_secciones(reverse('operations:checkout', args=[self.rack.pk]), MOMENTOS)
        self.assertIn(url, html)
        self.assertIn('1 de 4', html)

    def test_saltar_checkin_no_queda_anidado(self):
        html = self.client.get(reverse('operations:checkin', args=[self.rack.pk])).content.decode()
        inicio = html.index('id="checkinForm"')
        self.assertNotIn('<form', html[inicio:html.index('</form>', inicio)])
        self.assertIn('form="saltarForm"', html)


class PDFConFotosTest(FotosBase):
    def pdf(self, nombre, registro):
        resp = self.client.get(reverse(f'operations:{nombre}', args=[registro.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        paginas = PdfReader(io.BytesIO(resp.content)).pages
        return len(paginas), sum(len(p.images) for p in paginas)

    def comprobar(self, nombre, tipo, registro):
        paginas, imagenes = self.pdf(nombre, registro)
        for i, momento in enumerate(MOMENTOS):
            for j, medidas in enumerate(((600, 1200), (1200, 600))):
                # Colores distintos: reportlab reutiliza las imágenes idénticas.
                resp = self.subir(registro, momento.value, tipo, imagen(*medidas, color=(i * 80, j * 120, 90)))
                self.assertEqual(resp.status_code, 200)
        paginas_fotos, imagenes_fotos = self.pdf(nombre, registro)
        self.assertGreater(paginas_fotos, paginas)
        self.assertEqual(imagenes_fotos, imagenes + 6)

    def test_pdf_rack(self):
        self.comprobar('pdf_rack', 'rack', self.rack)

    def test_pdf_planta(self):
        self.comprobar('pdf_planta', 'planta', self.planta)

    def test_maximo_de_fotos_verticales(self):
        for momento, maximo in MAXIMOS_DE_EQUIPOS.items():
            for i in range(maximo):
                self.subir(momento=momento.value, archivo=imagen(400, 2000, color=(i * 50, len(momento) * 30, 10)))
        self.assertGreater(self.pdf('pdf_rack', self.rack)[0], 1)
