"""Fotos de las intervenciones: validación, reducción y armado para pantalla y PDF."""
import base64
import io

from django.core.exceptions import ValidationError
from django.db import transaction
from PIL import Image, ImageOps

from correctivos.models import InformeCorrectivo
from servicios.models import OrdenServicio

from .models import FotoIntervencion, MomentoFoto, RegistroActividad, VisitaAires

MAXIMOS = {MomentoFoto.ANTES: 4, MomentoFoto.DESPUES: 4, MomentoFoto.ORDEN: 2, MomentoFoto.CERTIFICADO: 2,
           MomentoFoto.DIAGNOSTICO: 2, MomentoFoto.TRABAJO: 2, MomentoFoto.CONCLUSION: 2}
# Las secciones de un informe de correctivo: solo existen ahí y son todas obligatorias.
DE_CORRECTIVO = (MomentoFoto.DIAGNOSTICO, MomentoFoto.TRABAJO, MomentoFoto.CONCLUSION)
# Obligatorias para cerrar cualquier informe (el certificado de disposición es opcional).
OBLIGATORIAS = (MomentoFoto.ANTES, MomentoFoto.DESPUES, MomentoFoto.ORDEN)
FALTAN_FOTOS = 'Falta al menos una foto en: {}.'

PESO_MAXIMO = 12 * 1024 * 1024
PIXELES_MAXIMOS = 50_000_000
# Los JPEG de muchos celulares se abren como MPO (varias imágenes en un archivo).
FORMATOS = {'JPEG', 'MPO', 'PNG', 'WEBP'}

# Recuadros del PDF (carta horizontal): fotos por fila y tamaño máximo en cm.
CAJAS_PDF = {
    MomentoFoto.ANTES: (3, 8.4, 8.0),
    MomentoFoto.DESPUES: (3, 8.4, 8.0),
    # La orden va más grande para que se lea (alto útil de la página: ~20 cm).
    MomentoFoto.ORDEN: (2, 12.8, 16.5),
    MomentoFoto.CERTIFICADO: (2, 12.8, 16.5),
}


def momentos_de(registro):
    """Los correctivos tienen sus propias secciones; el certificado de disposición solo existe en
    las órdenes de servicio."""
    if isinstance(registro, InformeCorrectivo):
        return list(DE_CORRECTIVO)
    return [m for m in MomentoFoto
            if m not in DE_CORRECTIVO and (m != MomentoFoto.CERTIFICADO or isinstance(registro, OrdenServicio))]


def obligatorias_de(registro):
    return DE_CORRECTIVO if isinstance(registro, InformeCorrectivo) else OBLIGATORIAS


def procesar_imagen(archivo, momento):
    """Devuelve (bytes JPEG, ancho, alto): orientada, reducida y sin EXIF (ni GPS)."""
    if archivo.size > PESO_MAXIMO:
        raise ValidationError('La foto pesa más de 12 MB. Elige una más liviana.')
    lado = 1600 if momento in (MomentoFoto.ORDEN, MomentoFoto.CERTIFICADO) else 1280
    ilegible = 'El archivo no es una foto válida. Usa una imagen JPG, PNG o WEBP.'
    enorme = 'La foto tiene demasiados píxeles. Toma una de menor resolución.'
    try:
        archivo.seek(0)
        with Image.open(archivo) as original:
            if original.format not in FORMATOS:
                raise ValidationError(ilegible)
            if original.width * original.height > PIXELES_MAXIMOS:
                raise ValidationError(enorme)
            original.draft('RGB', (lado, lado))  # JPEG: decodifica ya reducida (menos memoria)
            imagen = ImageOps.exif_transpose(original)
            if imagen.mode in ('RGBA', 'LA', 'PA') or 'transparency' in imagen.info:
                imagen = imagen.convert('RGBA')
                fondo = Image.new('RGB', imagen.size, 'white')
                fondo.paste(imagen, mask=imagen.getchannel('A'))
                imagen = fondo
            else:
                imagen = imagen.convert('RGB')
            imagen.thumbnail((lado, lado))
            imagen.info = {}  # sin metadatos heredados
            salida = io.BytesIO()
            imagen.save(salida, 'JPEG', quality=70, optimize=True)
    except ValidationError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ValidationError(enorme)
    except Exception:  # Pillow lanza errores muy variados con archivos dañados
        raise ValidationError(ilegible)
    return salida.getvalue(), imagen.width, imagen.height


def _bloqueo(modelo, pk):
    """Fila del registro bloqueada. Sin select_related: PostgreSQL no admite FOR UPDATE con LEFT JOIN."""
    return modelo.objects.select_for_update().filter(pk=pk).order_by('pk')


def _campo(registro):
    if isinstance(registro, InformeCorrectivo):
        return 'correctivo'
    if isinstance(registro, OrdenServicio):
        return 'orden_servicio'
    if isinstance(registro, VisitaAires):
        return 'registro_aires'
    return 'registro_rack' if isinstance(registro, RegistroActividad) else 'registro_planta'


def agregar_foto(registro, momento, archivo, constancia=False):
    """Procesa y guarda una foto, respetando el máximo por sección.
    `constancia`: soporte de un trabajo externo, que se adjunta sin haberlo iniciado."""
    if momento not in momentos_de(registro):
        raise ValidationError('Sección de foto no válida.')
    datos, ancho, alto = procesar_imagen(archivo, momento)  # fuera de la transacción: es lo lento
    with transaction.atomic():
        fila = _bloqueo(type(registro), registro.pk).first()
        if fila is None or (fila.cerrado and not (constancia and fila.esta_abierta)):
            raise ValidationError('El registro ya está cerrado; no admite más fotos.')
        maximo = MAXIMOS[momento]
        if fila.fotos.filter(momento=momento).count() >= maximo:
            raise ValidationError(f'Esta sección admite máximo {maximo} fotos.')
        return FotoIntervencion.objects.create(
            momento=momento, imagen=datos, ancho=ancho, alto=alto, tamano=len(datos),
            **{_campo(fila): fila},
        )


def eliminar_foto(foto):
    """Borra la foto solo si su registro sigue abierto."""
    with transaction.atomic():
        registro = foto.registro
        fila = _bloqueo(type(registro), registro.pk).first()
        if fila is None or fila.cerrado:
            raise ValidationError('El registro ya está cerrado; no se pueden quitar fotos.')
        foto.delete()


def secciones(registro, *momentos):
    """Las secciones (todas o las indicadas) con sus fotos, sin cargar los bytes."""
    por_momento = {}
    for foto in registro.fotos.defer('imagen'):
        por_momento.setdefault(foto.momento, []).append(foto)
    return [
        {'valor': m.value, 'etiqueta': m.label, 'maximo': MAXIMOS[m], 'fotos': por_momento.get(m.value, []),
         'obligatoria': m in obligatorias_de(registro)}
        for m in momentos_de(registro)
        if not momentos or m in momentos
    ]


def faltantes(registro):
    """Etiquetas de las secciones obligatorias que aún no tienen fotos, en orden."""
    cargadas = set(registro.fotos.values_list('momento', flat=True))
    return [m.label for m in obligatorias_de(registro) if m not in cargadas]


def aviso_faltantes(registro):
    """El mensaje para mostrar si no se puede cerrar por fotos; vacío si están todas."""
    faltan = faltantes(registro)
    return FALTAN_FOTOS.format(', '.join(faltan)) if faltan else ''


def _medidas_cm(ancho, alto, caja_ancho, caja_alto):
    """Tamaño que cabe en el recuadro sin deformar la foto."""
    escala = min(caja_ancho / ancho, caja_alto / alto)
    return f'{ancho * escala:.2f}', f'{alto * escala:.2f}'


def secciones_pdf(registro):
    """Solo las secciones con fotos, en filas y con la imagen embebida como data URI."""
    resultado = []
    fotos = list(registro.fotos.all())
    for momento in momentos_de(registro):
        por_fila, caja_ancho, caja_alto = CAJAS_PDF[momento]
        items = []
        for foto in (f for f in fotos if f.momento == momento):
            ancho_cm, alto_cm = _medidas_cm(foto.ancho, foto.alto, caja_ancho, caja_alto)
            datos = base64.b64encode(bytes(foto.imagen)).decode('ascii')
            items.append({'uri': f'data:image/jpeg;base64,{datos}', 'ancho_cm': ancho_cm, 'alto_cm': alto_cm})
        if items:
            filas = []
            for i in range(0, len(items), por_fila):
                fila = items[i:i + por_fila]
                filas.append({'fotos': fila, 'huecos': range(por_fila - len(fila))})
            resultado.append({
                'etiqueta': momento.label,
                'ancho_columna': f'{100 // por_fila}%',
                'filas': filas,
            })
    return resultado
