"""
¿Qué zonas ve cada usuario? Único punto de verdad del límite por zona.

- Coordinador con zonas asignadas: solo las tiendas de esas zonas (una tienda
  sin zona no la ve).
- Coordinador sin zonas: ve todo, para que nadie se quede sin acceso.
- Coordinador transversal y jefe: ven todo, tengan o no zonas.
- Técnico: su zona orienta (selectores), nunca restringe. Planeación: sin cambios.
"""
from django.db.models import Q

from .models import Rol


def zonas_visibles(usuario):
    """None = todas las zonas; si no, los ids de las que puede ver.
    Se consulta una sola vez por petición (queda guardado en el objeto usuario)."""
    if getattr(usuario, 'rol', None) != Rol.COORDINADOR or usuario.is_superuser:
        return None
    if not hasattr(usuario, '_zonas_visibles'):
        usuario._zonas_visibles = frozenset(usuario.zonas.values_list('pk', flat=True)) or None
    return usuario._zonas_visibles


def zona_visible(usuario, zona_id):
    """¿Puede ver algo de la zona `zona_id` (None = tienda sin zona)?"""
    ids = zonas_visibles(usuario)
    return ids is None or zona_id in ids


def zona_pedida(request):
    """El id de zona del filtro `?zona=` como texto; '' si no viene o no es un número."""
    valor = request.GET.get('zona', '').strip()
    return valor if valor.isascii() and valor.isdigit() and len(valor) < 19 else ''


def limitar_a_zonas(qs, usuario, campo='tienda__zona_id'):
    """Deja en `qs` solo lo de las zonas del usuario. `campo` es la ruta hasta el
    id de la zona; con varias rutas (p. ej. plan: rack o planta) basta que una cumpla.
    Son rutas por llaves foráneas: no duplican filas."""
    ids = zonas_visibles(usuario)
    if ids is None:
        return qs
    filtro = Q()
    for ruta in ([campo] if isinstance(campo, str) else campo):
        filtro |= Q(**{f'{ruta}__in': ids})
    return qs.filter(filtro)
