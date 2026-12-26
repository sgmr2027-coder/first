"""Ayudas compartidas por las pruebas."""
import base64
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, ImageDraw

from firmas import documentos, services as firmas

from . import fotos


def registrar_firma(usuario):
    """Deja al usuario con los textos aceptados y su firma dibujada: al finalizar firma solo."""
    imagen = Image.new('RGBA', (600, 200), (0, 0, 0, 0))
    ImageDraw.Draw(imagen).line([(30, 150), (200, 40), (350, 160), (500, 60)], fill=(20, 20, 20, 255), width=5)
    datos = io.BytesIO()
    imagen.save(datos, 'PNG')
    firmas.aceptar(usuario, (*documentos.OBLIGATORIOS, documentos.DIBUJO))
    firmas.guardar_dibujo(usuario, 'data:image/png;base64,' + base64.b64encode(datos.getvalue()).decode('ascii'))


def cargar_fotos(registro, momentos=None):
    """Deja una foto en cada sección indicada que esté vacía (por defecto, las obligatorias para cerrar)."""
    momentos = fotos.obligatorias_de(registro) if momentos is None else momentos
    datos = io.BytesIO()
    Image.new('RGB', (40, 40), 'gray').save(datos, 'JPEG')
    cargados = set(registro.fotos.values_list('momento', flat=True))
    for momento in (m for m in momentos if m not in cargados):
        fotos.agregar_foto(registro, momento, SimpleUploadedFile('foto.jpg', datos.getvalue()))
