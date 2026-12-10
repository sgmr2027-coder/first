"""¿Quién ve el módulo de Transportes?

- TRANSPORTES_ACTIVO=True  → todos los roles (según lo que cada uno hace).
- Si no, solo los roles del piloto (TRANSPORTES_ROLES_PILOTO).
"""
from django.conf import settings


def disponible(user):
    if not getattr(user, 'is_authenticated', False):
        return False
    return settings.TRANSPORTES_ACTIVO or user.rol in settings.TRANSPORTES_ROLES_PILOTO
