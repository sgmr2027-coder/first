"""Carpetas de los correctivos aprobados e indicadores por zona."""
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, DurationField, ExpressionWrapper, F, Q, Sum

from .models import Carpeta, Estado

APROBADOS = Q(estado=Estado.APROBADO)
CARPETAS = [
    ('use', Carpeta.USE.label, APROBADOS & Q(es_use=True)),
    ('sgen', Carpeta.SGEN.label, APROBADOS & Q(es_use=False, afecta_sgen=True)),
    ('general', Carpeta.GENERAL.label, APROBADOS & Q(es_use=False, afecta_sgen=False)),
]

CON_PARO = APROBADOS & Q(paro=True)
CONTEOS = {
    'aprobados': APROBADOS,
    **{clave: q for clave, _, q in CARPETAS},
    'sin_aprobar': Q(estado__in=(Estado.EN_REVISION, Estado.DEVUELTO)),
    'siguen_fuera': CON_PARO & Q(paro_hasta__isnull=True),
    'con_producto': APROBADOS & Q(producto_perdido=True),
}


def _horas(duracion):
    horas = Decimal((duracion or timedelta()) // timedelta(seconds=1)) / 3600
    return str(horas.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)).replace('.', ',')


def por_zona(qs):
    """Una fila por zona de la tienda (con una sola consulta) y el total. 'Sin zona' va al final."""
    paro = ExpressionWrapper(F('paro_hasta') - F('paro_desde'), output_field=DurationField())
    filas = list(
        qs.order_by().values('tienda__zona', 'tienda__zona__nombre').annotate(
            horas=Sum(paro, filter=CON_PARO & Q(paro_desde__isnull=False, paro_hasta__isnull=False)),
            **{clave: Count('pk', filter=q) for clave, q in CONTEOS.items()},
        )
    )
    filas.sort(key=lambda f: (f['tienda__zona'] is None, (f['tienda__zona__nombre'] or '').lower()))
    total = {clave: sum(f[clave] for f in filas) for clave in CONTEOS}
    total['horas'] = _horas(sum((f['horas'] or timedelta() for f in filas), timedelta()))
    for f in filas:
        f['zona_id'] = f.pop('tienda__zona')
        f['zona'] = f.pop('tienda__zona__nombre') or 'Sin zona'
        f['horas'] = _horas(f['horas'])
    return {'filas': filas, 'total': total}
