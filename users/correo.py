"""Correo corporativo: a quién se le pide y qué direcciones se aceptan.

Lo registran todos menos los técnicos. El contratista usa el de su empresa; los demás,
uno del dominio settings.CORREO_DOMINIO."""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from .models import Rol

LARGO_MAXIMO = 254  # el de la columna: PostgreSQL rechaza uno más largo


def requiere(usuario):
    return usuario.is_authenticated and usuario.rol != Rol.TECNICO


def _revisar(usuario, texto):
    """Normaliza y comprueba formato y dominio, sin consultar la base."""
    correo = str(texto or '').strip().lower()
    if not correo:
        raise ValidationError('Escribe tu correo.')
    if len(correo) > LARGO_MAXIMO:
        raise ValidationError('El correo es demasiado largo.')
    try:
        validate_email(correo)
    except ValidationError:
        raise ValidationError('Ese correo no está bien escrito. Ejemplo: nombre@empresa.com')
    if usuario.rol != Rol.CONTRATISTA and correo.rpartition('@')[2] != settings.CORREO_DOMINIO:
        raise ValidationError(f'Usa tu correo corporativo, terminado en @{settings.CORREO_DOMINIO}.')
    return correo


def validar(usuario, texto):
    """El correo listo para guardar; ValidationError si no sirve o ya lo usa otra persona."""
    correo = _revisar(usuario, texto)
    if get_user_model().objects.filter(email__iexact=correo).exclude(pk=usuario.pk).exists():
        raise ValidationError('Ese correo ya está registrado en SIGMA. Revisa que sea el tuyo '
                              'o pide ayuda al administrador.')
    return correo


def pendiente(usuario):
    """¿Se le pide correo y el que tiene no sirve?"""
    if not requiere(usuario):
        return False
    try:
        _revisar(usuario, usuario.email)
    except ValidationError:
        return True
    return False
