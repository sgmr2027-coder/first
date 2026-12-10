"""Operaciones de Transportes. Cada cambio de estado deja su evento en la
línea de tiempo y se hace dentro de una transacción."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .models import Accion, Estado, EventoTransporte, TipoRegistro, Transporte


def paradas_del_dia(usuario, fecha, excluir=None):
    """Paradas vigentes (no rechazadas) del técnico en la fecha, en orden de hora."""
    qs = (Transporte.objects.filter(usuario=usuario, tipo=TipoRegistro.PARADA, fecha=fecha)
          .exclude(estado=Estado.RECHAZADO).order_by('hora', 'id'))
    if excluir is not None:
        qs = qs.exclude(pk=excluir.pk)
    return qs


def _evento(t, usuario, accion, comentario='', anterior=None, nuevo=None):
    EventoTransporte.objects.create(transporte=t, usuario=usuario, accion=accion, comentario=comentario,
                                    valor_anterior=anterior, valor_nuevo=nuevo)


@transaction.atomic
def registrar(usuario, tipo, datos):
    """Crea una parada o un vale con los datos ya validados por el formulario."""
    t = Transporte(usuario=usuario, tipo=tipo, **datos)
    if tipo == TipoRegistro.PARADA:
        # Bloquea las paradas del día para que dos envíos simultáneos no queden ambos como la #1.
        previas = list(paradas_del_dia(usuario, t.fecha).select_for_update())
        t.secuencia = len(previas) + 1
        if t.secuencia == 1:
            t.valor_reportado = 0
    t.save()
    _evento(t, usuario, Accion.CREADO, nuevo=t.valor_reportado)
    return t


@transaction.atomic
def reenviar(t, usuario, datos):
    """Quien lo registró corrige un registro devuelto y lo vuelve a enviar."""
    t = Transporte.objects.select_for_update().get(pk=t.pk)
    if not t.puede_corregir(usuario):
        raise PermissionDenied('Solo se puede corregir un registro devuelto, y solo quien lo registró.')
    anterior = t.valor_reportado
    for campo, valor in datos.items():
        setattr(t, campo, valor)
    if t.es_parada_inicial:
        t.valor_reportado = 0
    t.estado = Estado.PENDIENTE
    t.valor_aprobado = None
    t.save()
    _evento(t, usuario, Accion.REENVIADO, anterior=anterior, nuevo=t.valor_reportado)
    return t


def _revisar(t, revisor):
    t = Transporte.objects.select_for_update().get(pk=t.pk)
    if not t.puede_revisar(revisor):
        raise PermissionDenied('Este registro no está pendiente de tu revisión.')
    return t


@transaction.atomic
def aprobar(t, revisor, valor=None, comentario=''):
    """Aprueba; si `valor` difiere del reportado se exige el motivo del ajuste."""
    t = _revisar(t, revisor)
    valor = t.valor_reportado if valor is None else int(valor)
    if t.es_parada_inicial and valor:
        raise ValidationError('La primera parada del día es el punto de inicio: su valor es $0.')
    if valor != t.valor_reportado:
        if not comentario.strip():
            raise ValidationError('Escribe el motivo del ajuste de valor.')
        _evento(t, revisor, Accion.VALOR_AJUSTADO, comentario.strip(), t.valor_reportado, valor)
    t.valor_aprobado = valor
    t.estado = Estado.APROBADO
    t.comentario_revision = comentario.strip()
    t.revisado_por, t.revisado_en = revisor, timezone.now()
    t.save()
    _evento(t, revisor, Accion.APROBADO, nuevo=valor)
    return t


@transaction.atomic
def devolver(t, revisor, comentario):
    t = _revisar(t, revisor)
    if not comentario.strip():
        raise ValidationError('Escribe por qué lo devuelves, para que sepan qué corregir.')
    t.estado = Estado.DEVUELTO
    t.comentario_revision = comentario.strip()
    t.revisado_por, t.revisado_en = revisor, timezone.now()
    t.save()
    _evento(t, revisor, Accion.DEVUELTO, comentario.strip())
    return t


@transaction.atomic
def rechazar(t, revisor, comentario):
    t = _revisar(t, revisor)
    if not comentario.strip():
        raise ValidationError('Escribe el motivo del rechazo.')
    t.estado = Estado.RECHAZADO
    t.comentario_revision = comentario.strip()
    t.revisado_por, t.revisado_en = revisor, timezone.now()
    t.save()
    _evento(t, revisor, Accion.RECHAZADO, comentario.strip())
    return t
