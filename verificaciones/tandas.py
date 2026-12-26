"""Avance de las tandas: cuántos equipos de cada tienda ya se enviaron y se aprobaron."""
from django.utils import timezone

from inventory.models import (
    AireAcondicionado, CamaraFrigorifica, Nevera, PlantaElectrica, Rack,
)
from servicios.models import TrampaGrasa

from .models import Tipo
from .services import historial

AVISO_DIAS = 3
ESTADOS = {
    'terminada': ('Terminada', 'text-bg-success'), 'a_tiempo': ('A tiempo', 'text-bg-primary'),
    'por_vencer': ('Por vencer', 'text-bg-warning'), 'atrasada': ('Atrasada', 'text-bg-danger'),
    'sin_empezar': ('Sin empezar', 'text-bg-secondary'), 'sin_tiendas': ('Sin tiendas', 'text-bg-light border'),
}


def _equipos_por_tienda(tiendas):
    """{tienda_id: [(tipo, pk)]} de los equipos activos. Una consulta por tabla."""
    por_tienda = {pk: [] for pk in tiendas}
    activos = {'activo': True, 'tienda_id__in': list(por_tienda)}
    for pk, tienda, clase in Rack.objects.filter(**activos).values_list('pk', 'tienda_id', 'clase'):
        por_tienda[tienda].append((clase, pk))  # la clase es el tipo: rack o unidad
    for tipo, modelo in ((Tipo.PLANTA, PlantaElectrica), (Tipo.AIRE, AireAcondicionado),
                         (Tipo.TRAMPA, TrampaGrasa), (Tipo.NEVERA, Nevera), (Tipo.CAMARA, CamaraFrigorifica)):
        for pk, tienda in modelo.objects.filter(**activos).values_list('pk', 'tienda_id'):
            por_tienda[tienda].append((tipo.value, pk))
    return por_tienda


def estado_de(tanda, tiendas, hoy):
    """`tiendas` son las filas de avance. El límite que cuenta es el de los técnicos mientras falte
    algo por enviar, y después el de aprobación."""
    if not tiendas:
        return 'sin_tiendas'
    if all(t['terminada'] for t in tiendas):
        return 'terminada'
    if hoy < tanda.inicio:
        return 'sin_empezar'
    enviado = all(t['equipos'] and t['enviados'] == t['equipos'] for t in tiendas)
    limite = tanda.limite_aprobacion if enviado else tanda.limite_tecnicos
    if hoy > limite:
        return 'atrasada'
    return 'por_vencer' if (limite - hoy).days <= AVISO_DIAS else 'a_tiempo'


def avance(asignaciones, tandas, hoy=None):
    """Una fila por tanda, con sus tiendas. `asignaciones` son las TandaTienda que se pueden ver
    (con select_related('tienda__zona')). Un equipo cuenta como aprobado mientras su verificación
    siga vigente, aunque sea de antes de la tanda; como enviado, también si está por aprobar."""
    hoy = hoy or timezone.localdate()
    asignaciones = list(asignaciones)
    equipos = _equipos_por_tienda([a.tienda_id for a in asignaciones])
    datos = historial([c for claves in equipos.values() for c in claves])
    por_tanda = {t.pk: [] for t in tandas}
    for a in asignaciones:
        claves = equipos[a.tienda_id]
        aprobados = {c for c in claves if datos[c][1] and hoy <= datos[c][1]}
        enviados = aprobados | {c for c in claves if datos[c][0]}
        por_tanda[a.tanda_id].append({
            'tienda': a.tienda, 'equipos': len(claves), 'enviados': len(enviados), 'aprobados': len(aprobados),
            'terminada': bool(claves) and len(aprobados) == len(claves),
        })
    filas = []
    for tanda in tandas:
        tiendas = por_tanda[tanda.pk]
        estado = estado_de(tanda, tiendas, hoy)
        etiqueta, color = ESTADOS[estado]
        filas.append({
            'tanda': tanda, 'tiendas': tiendas, 'estado': estado, 'etiqueta': etiqueta, 'color': color,
            'abierta': estado in ('a_tiempo', 'por_vencer', 'atrasada'),
            **{c: sum(t[c] for t in tiendas) for c in ('equipos', 'enviados', 'aprobados')},
        })
    return filas
