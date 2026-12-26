"""Fotos de la verificación: placa y equipo completo, una de cada una."""
from django.core.exceptions import ValidationError
from django.db import transaction

from operations.fotos import procesar_imagen
from operations.models import MomentoFoto

from .models import FotoVerificacion, MomentoVerificacion, Tipo, Verificacion

CERRADA = 'Esta verificación ya se envió; las fotos no se pueden cambiar.'


def momentos_de(verificacion):
    """Las trampas no tienen placa."""
    return [m for m in MomentoVerificacion
            if m != MomentoVerificacion.PLACA or verificacion.tipo != Tipo.TRAMPA]


def secciones(verificacion):
    """Las secciones que pinta operations/_fotos.html, sin cargar los bytes."""
    por_momento = {}
    for foto in verificacion.fotos.defer('imagen'):
        por_momento.setdefault(foto.momento, []).append(foto)
    return [{'valor': m.value, 'etiqueta': m.label, 'maximo': 1, 'fotos': por_momento.get(m.value, []),
             'obligatoria': True} for m in momentos_de(verificacion)]


def _bloqueada(pk):
    return Verificacion.objects.select_for_update().filter(pk=pk).order_by('pk').first()


def agregar(verificacion, momento, archivo):
    if momento not in momentos_de(verificacion):
        raise ValidationError('Sección de foto no válida.')
    # La placa se guarda con la resolución de un documento, para que se pueda leer.
    nitidez = MomentoFoto.ORDEN if momento == MomentoVerificacion.PLACA else MomentoFoto.ANTES
    imagen, ancho, alto = procesar_imagen(archivo, nitidez)  # fuera de la transacción: es lo lento
    with transaction.atomic():
        fila = _bloqueada(verificacion.pk)
        if fila is None or not fila.editable:
            raise ValidationError(CERRADA)
        if fila.tecnico_id != verificacion.tecnico_id:
            raise ValidationError('Otro técnico está continuando esta verificación.')
        if fila.fotos.filter(momento=momento).exists():
            raise ValidationError('Ya hay una foto. Quítala para poner otra.')
        return FotoVerificacion.objects.create(verificacion=fila, momento=momento, imagen=imagen, ancho=ancho,
                                               alto=alto, tamano=len(imagen))


def eliminar(foto):
    with transaction.atomic():
        fila = _bloqueada(foto.verificacion_id)
        if fila is None or not fila.editable:
            raise ValidationError(CERRADA)
        foto.delete()
