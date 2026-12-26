"""
¿Qué zonas ve cada usuario? Único punto de verdad del límite por zona.

- Coordinador con zonas asignadas: solo las tiendas de esas zonas (una tienda
  sin zona no la ve).
- Coordinador sin zonas: ve todo, para que nadie se quede sin acceso.
- Coordinador transversal y jefe: ven todo, tengan o no zonas.
- Técnico: su zona orienta (selectores), nunca restringe. Planeación: sin cambios.
- Zona con subzonas: quien la tiene asignada ve sus subzonas, y filtrar por ella las incluye.
"""
from django.db.models import Q

from inventory.models import Zona

from .models import Rol


def zonas_visibles(usuario):
    """None = todas las zonas; si no, los ids de las que puede ver.
    Se consulta una sola vez por petición (queda guardado en el objeto usuario)."""
    if getattr(usuario, 'rol', None) != Rol.COORDINADOR or usuario.is_superuser:
        return None
    if not hasattr(usuario, '_zonas_visibles'):
        propias = Zona.objects.filter(Q(usuarios=usuario) | Q(principal__usuarios=usuario))
        usuario._zonas_visibles = frozenset(propias.values_list('pk', flat=True)) or None
    return usuario._zonas_visibles


def zona_visible(usuario, zona_id):
    """¿Puede ver algo de la zona `zona_id` (None = tienda sin zona)?"""
    ids = zonas_visibles(usuario)
    return ids is None or zona_id in ids


def zona_pedida(request):
    """El id de zona del filtro `?zona=` como texto; '' si no viene o no es un número."""
    valor = request.GET.get('zona', '').strip()
    return valor if valor.isascii() and valor.isdigit() and len(valor) < 19 else ''


def ids_de_zona(zona_id):
    """Lo que abarca un filtro por zona: ella y sus subzonas (subconsulta, para usar con `__in`)."""
    return Zona.objects.filter(Q(pk=zona_id) | Q(principal_id=zona_id)).values('pk')


def zonas_para_filtro(usuario, zonas=None):
    """Las opciones de un selector de zona, con `etiqueta`: cada principal y debajo sus subzonas.
    `zonas` son las candidatas (por defecto, las activas). La principal de una subzona se ofrece
    también si el usuario ve todas sus subzonas, aunque no esté entre las candidatas."""
    if zonas is None:
        zonas = Zona.objects.filter(activo=True)
    visibles = {z.pk: z for z in limitar_a_zonas(zonas, usuario, 'pk').select_related('principal')}
    faltan = {z.principal_id: z.principal for z in visibles.values()
              if z.principal_id and z.principal_id not in visibles and z.principal.activo}
    ids = zonas_visibles(usuario)
    if faltan and ids is not None:
        ajenas = Zona.objects.filter(principal_id__in=faltan).exclude(pk__in=ids)
        for pk in ajenas.values_list('principal_id', flat=True):
            faltan.pop(pk, None)
    visibles.update(faltan)
    hijas = {}
    for zona in sorted(visibles.values(), key=lambda z: z.nombre.lower()):
        hijas.setdefault(zona.principal_id if zona.principal_id in visibles else None, []).append(zona)
    opciones = []
    for zona in hijas.get(None, []):
        zona.etiqueta = f'{zona.nombre} (todas)' if zona.tiene_subzonas else zona.nombre
        opciones.append(zona)
        for hija in hijas.get(zona.pk, []):
            hija.etiqueta = '\u00a0\u00a0\u00a0' + hija.nombre
            opciones.append(hija)
    return opciones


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
