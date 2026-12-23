"""Ayudas compartidas por las pruebas."""
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from . import fotos


def cargar_fotos(registro, momentos=fotos.OBLIGATORIAS):
    """Deja una foto en cada sección indicada que esté vacía (por defecto, las obligatorias para cerrar)."""
    datos = io.BytesIO()
    Image.new('RGB', (40, 40), 'gray').save(datos, 'JPEG')
    cargados = set(registro.fotos.values_list('momento', flat=True))
    for momento in (m for m in momentos if m not in cargados):
        fotos.agregar_foto(registro, momento, SimpleUploadedFile('foto.jpg', datos.getvalue()))
