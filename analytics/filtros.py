"""Filtros de Reportes: único punto que los lee y normaliza (pantalla, CSV y opciones).

Un valor que no se puede aplicar (basura, de otra zona, sin datos) se ignora aquí
mismo, así los selectores, las tarjetas, la tabla y el CSV muestran lo mismo.
"""
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import NamedTuple

from django.contrib.auth import get_user_model
from django.db.models import Q, QuerySet
from django.utils import timezone
from django.utils.http import urlencode

from firmas.services import pendientes_de
from inventory.models import Rack, RegistroPlanta, Tienda
from operations.models import RegistroActividad, VisitaAires
from planning.models import EstadoOrden
from servicios.models import EmpresaContratista, TipoServicio
from servicios.permisos import ordenes_visibles
from users.zonas import ids_de_zona, limitar_a_zonas, zonas_para_filtro

# Tipo de equipo → título del contador de visitas.
TIPOS = {
    'todos': 'todos los equipos',
    'racks': 'Racks',
    'unidades': 'Unidades 1 a 1',
    'plantas': 'Plantas',
    'aires': 'Aires acondicionados',
    **dict(TipoServicio.choices),
}


@dataclass(frozen=True)
class Filtros:
    """Los filtros que de verdad se aplican. Los ids van como texto; '' = sin filtro."""
    zona: str = ''
    tienda: str = ''
    tipo_activo: str = 'todos'
    responsable: str = ''  # 't:ID' (técnico) o 'e:ID' (empresa), como en servicios
    fecha_inicio: date | None = None
    fecha_fin: date | None = None
    firma: str = ''  # 'pendiente' = solo los informes que al usuario le falta firmar

    def query(self):
        """Parámetros para los enlaces de exportar."""
        return urlencode({
            'tienda': self.tienda, 'tipo_activo': self.tipo_activo,
            'fecha_inicio': self.fecha_inicio.isoformat() if self.fecha_inicio else '',
            'fecha_fin': self.fecha_fin.isoformat() if self.fecha_fin else '',
            'zona': self.zona, 'responsable': self.responsable, 'firma': self.firma,
        })


class Registros(NamedTuple):
    """Querysets (sin evaluar) de lo que entra al historial."""
    racks: QuerySet  # racks y unidades 1 a 1 (mismo modelo de registro)
    plantas: QuerySet
    aires: QuerySet
    internas: QuerySet  # aceite y trampas diligenciados en SIGMA: cuentan por iniciada_en
    externas: QuerySet  # marcados como hechos: cuentan por fecha_realizada


class Opciones(NamedTuple):
    """Lo que ofrecen los selectores; responsables como pares (valor, nombre)."""
    zonas: list
    tiendas: list
    tecnicos: list
    contratistas: list


def registros(usuario, f):
    """Los cinco querysets con los filtros `f` aplicados y limitados a las zonas del usuario.

    Las fechas se filtran como rango de fecha-hora (no con __date) para que la
    base de datos use el índice de hora_inicio.
    """
    racks = limitar_a_zonas(RegistroActividad.objects.all(), usuario, 'rack__tienda__zona_id')
    plantas = limitar_a_zonas(RegistroPlanta.objects.all(), usuario, 'planta__tienda__zona_id')
    aires = limitar_a_zonas(VisitaAires.objects.all(), usuario)
    servicios = ordenes_visibles(usuario).filter(
        reemplazada=False, estado__in=(EstadoOrden.EN_EJECUCION, EstadoOrden.COMPLETADA))
    internas = servicios.filter(iniciada_en__isnull=False, fecha_realizada__isnull=True)
    externas = servicios.filter(fecha_realizada__isnull=False)

    if f.zona:
        zonas = ids_de_zona(f.zona)
        racks = racks.filter(rack__tienda__zona_id__in=zonas)
        plantas = plantas.filter(planta__tienda__zona_id__in=zonas)
        aires = aires.filter(tienda__zona_id__in=zonas)
        internas, externas = internas.filter(tienda__zona_id__in=zonas), externas.filter(tienda__zona_id__in=zonas)
    if f.tienda:
        racks = racks.filter(rack__tienda_id=f.tienda)
        plantas = plantas.filter(planta__tienda_id=f.tienda)
        aires = aires.filter(tienda_id=f.tienda)
        internas, externas = internas.filter(tienda_id=f.tienda), externas.filter(tienda_id=f.tienda)
    if f.fecha_inicio:
        desde = timezone.make_aware(datetime.combine(f.fecha_inicio, time.min))
        racks, plantas = racks.filter(hora_inicio__gte=desde), plantas.filter(hora_inicio__gte=desde)
        aires, internas = aires.filter(hora_inicio__gte=desde), internas.filter(iniciada_en__gte=desde)
        externas = externas.filter(fecha_realizada__gte=f.fecha_inicio)
    if f.fecha_fin:
        externas = externas.filter(fecha_realizada__lte=f.fecha_fin)
        if f.fecha_fin < date.max:
            hasta = timezone.make_aware(datetime.combine(f.fecha_fin + timedelta(days=1), time.min))
            racks, plantas = racks.filter(hora_inicio__lt=hasta), plantas.filter(hora_inicio__lt=hasta)
            aires, internas = aires.filter(hora_inicio__lt=hasta), internas.filter(iniciada_en__lt=hasta)

    if f.tipo_activo in ('racks', 'unidades'):
        clase = Rack.Clase.RACK if f.tipo_activo == 'racks' else Rack.Clase.UNIDAD
        racks, plantas, aires = racks.filter(rack__clase=clase), plantas.none(), aires.none()
        internas, externas = internas.none(), externas.none()
    elif f.tipo_activo == 'plantas':
        racks, aires, internas, externas = racks.none(), aires.none(), internas.none(), externas.none()
    elif f.tipo_activo == 'aires':
        racks, plantas, internas, externas = racks.none(), plantas.none(), internas.none(), externas.none()
    elif f.tipo_activo in TipoServicio.values:
        racks, plantas, aires = racks.none(), plantas.none(), aires.none()
        internas, externas = internas.filter(tipo=f.tipo_activo), externas.filter(tipo=f.tipo_activo)

    if f.firma:
        pendientes = pendientes_de(usuario)
        racks, plantas, aires = (qs.filter(pk__in=pendientes[clave].order_by().values('pk'))
                                 for qs, clave in ((racks, 'racks'), (plantas, 'plantas'), (aires, 'aires')))
        internas = internas.filter(pk__in=pendientes['servicios'].order_by().values('pk'))
        externas = externas.none()  # sin informe de SIGMA: no hay nada que firmar

    if f.responsable:
        clase, _, pk = f.responsable.partition(':')
        if clase == 't':
            racks, plantas, aires = (qs.filter(tecnico_id=pk) for qs in (racks, plantas, aires))
            internas, externas = internas.filter(tecnico_id=pk), externas.filter(tecnico_id=pk)
        else:
            racks, plantas, aires = racks.none(), plantas.none(), aires.none()
            internas, externas = internas.filter(empresa_id=pk), externas.filter(empresa_id=pk)

    return Registros(racks, plantas, aires, internas, externas)


def _con_datos(modelo, querysets, campo):
    """Los objetos de `modelo` que aparecen en `campo` de alguno de los querysets (en una consulta)."""
    condicion = Q()
    for qs in querysets:
        condicion |= Q(pk__in=qs.order_by().values(campo).distinct())
    return modelo.objects.filter(condicion)


def _pares(prefijo, objetos, nombre):
    return sorted(((f'{prefijo}:{o.pk}', nombre(o)) for o in objetos), key=lambda par: par[1].lower())


def _fecha(valor):
    try:
        return datetime.strptime(valor, '%Y-%m-%d').date()
    except ValueError:
        return None


def leer_filtros(request):
    """(Filtros, Opciones) de la petición."""
    usuario = request.user
    pedido = {k: request.GET.get(k, '').strip()
              for k in ('zona', 'tienda', 'tipo_activo', 'responsable', 'fecha_inicio', 'fecha_fin', 'firma')}

    zonas = zonas_para_filtro(usuario)
    zona = pedido['zona'] if pedido['zona'] in {str(z.pk) for z in zonas} else ''

    qs_tiendas = limitar_a_zonas(Tienda.objects.order_by('nombre'), usuario, 'zona_id')
    if zona:
        qs_tiendas = qs_tiendas.filter(zona_id__in=ids_de_zona(zona))
    tiendas = list(qs_tiendas)

    filtros = Filtros(
        zona=zona,
        tienda=pedido['tienda'] if pedido['tienda'] in {str(t.pk) for t in tiendas} else '',
        tipo_activo=pedido['tipo_activo'] if pedido['tipo_activo'] in TIPOS else 'todos',
        fecha_inicio=_fecha(pedido['fecha_inicio']),
        fecha_fin=_fecha(pedido['fecha_fin']),
        firma='pendiente' if pedido['firma'] == 'pendiente' else '',
    )

    # Responsables: solo quienes tienen filas con los demás filtros.
    sin_responsable = registros(usuario, filtros)
    tecnicos = _pares('t', _con_datos(get_user_model(), sin_responsable, 'tecnico_id'), lambda u: u.nombre_visible)
    contratistas = _pares('e', _con_datos(EmpresaContratista, (sin_responsable.internas, sin_responsable.externas),
                                          'empresa_id'), lambda e: e.nombre)
    if pedido['responsable'] in {valor for valor, _ in tecnicos + contratistas}:
        filtros = replace(filtros, responsable=pedido['responsable'])

    return filtros, Opciones(zonas, tiendas, tecnicos, contratistas)
