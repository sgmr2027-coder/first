"""Qué informes de correctivos ve cada quien."""
from users.models import Rol
from users.zonas import limitar_a_zonas

from .models import Estado, InformeCorrectivo


def visibles(usuario):
    """El técnico, los suyos; gestión, los enviados de sus zonas (el borrador es solo de su dueño)."""
    if getattr(usuario, 'rol', None) == Rol.TECNICO:
        return InformeCorrectivo.objects.filter(tecnico=usuario)
    if getattr(usuario, 'is_gestion', False):
        return limitar_a_zonas(InformeCorrectivo.objects.exclude(estado=Estado.BORRADOR), usuario,
                               'tienda__zona_id')
    return InformeCorrectivo.objects.none()
