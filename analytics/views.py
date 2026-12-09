import calendar
import csv
import heapq
from datetime import date, datetime, time, timedelta
from itertools import islice

from django.db.models import Avg, F, ExpressionWrapper, DurationField, Count, Q, Sum
from django.http import StreamingHttpResponse
from django.utils import timezone
from django.views.generic import TemplateView, View

from users.mixins import GestionRequiredMixin
from inventory.models import Tienda, RegistroPlanta
from operations.models import RegistroActividad
from planning.models import EstadoOrden, OrdenPreventiva


def _filtros(request):
    """Lee los filtros de Reportes: (tienda_id, fecha_inicio, fecha_fin, tipo_activo)."""
    tienda_id = request.GET.get('tienda', '').strip()
    tipo_activo = request.GET.get('tipo_activo', 'todos')
    fechas = []
    for nombre in ('fecha_inicio', 'fecha_fin'):
        try:
            fechas.append(datetime.strptime(request.GET.get(nombre, '').strip(), '%Y-%m-%d').date())
        except ValueError:
            fechas.append(None)
    return tienda_id if tienda_id.isdigit() else '', fechas[0], fechas[1], tipo_activo


def _registros(tienda_id, fecha_inicio, fecha_fin, tipo_activo):
    """Querysets (sin evaluar) de visitas de racks y de plantas con los filtros aplicados.

    Las fechas se filtran como rango de fecha-hora (no con __date) para que la
    base de datos use el índice de hora_inicio.
    """
    racks = RegistroActividad.objects.all()
    plantas = RegistroPlanta.objects.all()
    if tienda_id:
        racks = racks.filter(rack__tienda_id=tienda_id)
        plantas = plantas.filter(planta__tienda_id=tienda_id)
    if fecha_inicio:
        desde = timezone.make_aware(datetime.combine(fecha_inicio, time.min))
        racks, plantas = racks.filter(hora_inicio__gte=desde), plantas.filter(hora_inicio__gte=desde)
    if fecha_fin:
        hasta = timezone.make_aware(datetime.combine(fecha_fin + timedelta(days=1), time.min))
        racks, plantas = racks.filter(hora_inicio__lt=hasta), plantas.filter(hora_inicio__lt=hasta)
    if tipo_activo == 'racks':
        plantas = plantas.none()
    elif tipo_activo == 'plantas':
        racks = racks.none()
    return racks, plantas


# Campos que usan la tabla del historial y el CSV (evita traer los checklists completos).
_CAMPOS_TECNICO = ('tecnico__id', 'tecnico__username', 'tecnico__first_name', 'tecnico__last_name',
                   'tecnico__nombre_completo')


def _historial(racks, plantas, limite=None):
    """Visitas de racks y plantas, de la más reciente a la más antigua.

    Cada tabla se ordena (y se limita) en la base de datos y luego se intercalan
    sin cargar todo en memoria.
    """
    racks = (racks.select_related('rack__tienda', 'tecnico').order_by('-hora_inicio')
             .only('id', 'hora_inicio', 'hora_fin', 'cerrado', 'tipo_actividad',
                   'rack__id_qr', 'rack__tienda__nombre', *_CAMPOS_TECNICO))
    plantas = (plantas.select_related('planta__tienda', 'tecnico').order_by('-hora_inicio')
               .only('id', 'hora_inicio', 'hora_fin', 'cerrado', 'fecha',
                     'planta__id_qr', 'planta__tienda__nombre', *_CAMPOS_TECNICO))
    if limite:
        racks, plantas = racks[:limite], plantas[:limite]

    def marcar(qs, tipo):
        for r in qs.iterator(chunk_size=500) if not limite else qs:
            r.tipo_equipo = tipo
            yield r

    unidos = heapq.merge(marcar(racks, 'Rack'), marcar(plantas, 'Planta'),
                         key=lambda r: r.hora_inicio, reverse=True)
    return list(islice(unidos, limite)) if limite else unidos


def _get_cerrados_merged(request, limite=None):
    """Historial unificado de racks y plantas con los filtros de la petición."""
    return _historial(*_registros(*_filtros(request)), limite=limite)


def _pct(hechos, total):
    return round(hechos / total * 100, 1) if total else None


def _resumen(ordenes, hoy):
    """Cumplimiento de un grupo de preventivos programados (sin cancelados).

    - programados: todo lo que el coordinador programó en el periodo.
    - exigibles: lo que ya debía estar hecho (completado o con fecha límite vencida).
    - pct: completados / exigibles (no castiga lo que sigue en plazo).
    """
    activas = [o for o in ordenes if o.estado != EstadoOrden.CANCELADA]
    completados = sum(1 for o in activas if o.estado == EstadoOrden.COMPLETADA)
    exigibles = sum(1 for o in activas if o.estado == EstadoOrden.COMPLETADA or o.fecha_limite < hoy)
    return {
        'programados': len(activas),
        'hechos': completados,
        'total': exigibles,
        'en_plazo': len(activas) - exigibles,
        'vencidos': sum(1 for o in activas if o.esta_vencida(hoy)),
        'pct': _pct(completados, exigibles),
    }


def _calcular_cobertura_preventivos(fecha_inicio, fecha_fin, tienda_id=None):
    """
    Cumplimiento de preventivos según la PROGRAMACIÓN de los coordinadores:
    se compara lo completado contra los preventivos programados (tickets MP-T)
    del periodo, separado en Racks y Plantas, en total, por zona y por el
    técnico asignado a cada preventivo. Sin fechas, se usa el mes en curso.
    """
    hoy = timezone.localdate()
    if not fecha_inicio and not fecha_fin:
        fecha_inicio = hoy.replace(day=1)
        fecha_fin = date(hoy.year, hoy.month, calendar.monthrange(hoy.year, hoy.month)[1])

    qs = OrdenPreventiva.objects.filter(reemplazada=False).select_related('tienda__zona', 'tecnico')
    if fecha_inicio:
        qs = qs.filter(fecha_programada__gte=fecha_inicio)
    if fecha_fin:
        qs = qs.filter(fecha_programada__lte=fecha_fin)
    if tienda_id:
        qs = qs.filter(tienda_id=tienda_id)
    ordenes = list(qs)
    racks = [o for o in ordenes if o.rack_id]
    plantas = [o for o in ordenes if o.planta_id]

    cobertura_global = {'racks': _resumen(racks, hoy), 'plantas': _resumen(plantas, hoy)}

    def agrupar(clave, etiqueta):
        grupos = {}
        for o in ordenes:
            g = grupos.setdefault(clave(o), {'nombre': etiqueta(o), 'racks': [], 'plantas': []})
            g['racks' if o.rack_id else 'plantas'].append(o)
        filas = []
        for k, g in grupos.items():
            r, p = _resumen(g['racks'], hoy), _resumen(g['plantas'], hoy)
            filas.append({
                'clave': k, 'nombre': g['nombre'],
                'racks_total': r['total'], 'racks_hechos': r['hechos'], 'racks_pct': r['pct'],
                'racks_programados': r['programados'], 'racks_vencidos': r['vencidos'],
                'plantas_total': p['total'], 'plantas_hechos': p['hechos'], 'plantas_pct': p['pct'],
                'plantas_programados': p['programados'], 'plantas_vencidos': p['vencidos'],
            })
        return filas

    por_zona = agrupar(lambda o: o.tienda.zona_id,
                       lambda o: o.tienda.zona.nombre if o.tienda.zona_id else 'Sin zona asignada')
    for f in por_zona:
        f['zona'] = f['nombre']
    por_zona.sort(key=lambda f: (f['clave'] is None, f['nombre']))

    por_tecnico = agrupar(lambda o: o.tecnico_id, lambda o: o.tecnico)
    for f in por_tecnico:
        f['tecnico'] = f['nombre']
    por_tecnico.sort(key=lambda f: (f['tecnico'] is None, str(f['tecnico'] or '').lower()))

    return {
        'cobertura_global': cobertura_global,
        'cobertura_por_zona': por_zona,
        'cobertura_por_tecnico': por_tecnico,
        'cobertura_desde': fecha_inicio,
        'cobertura_hasta': fecha_fin,
    }


class DashboardView(GestionRequiredMixin, TemplateView):
    """Dashboard premium: Visitas totales, MTTR, filtros y soporte para Racks y Plantas."""
    template_name = 'analytics/dashboard.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        request = self.request

        # Filtros (GET)
        tienda_id, fecha_inicio, fecha_fin, tipo_activo = _filtros(request)
        fecha_inicio_str = fecha_inicio.isoformat() if fecha_inicio else ''
        fecha_fin_str = fecha_fin.isoformat() if fecha_fin else ''
        racks_qs, plantas_qs = _registros(tienda_id, fecha_inicio, fecha_fin, tipo_activo)

        # Conteos
        context['visitas_conteo'] = racks_qs.count() + plantas_qs.count()
        if tipo_activo == 'racks':
            context['titulo_contador'] = 'Visitas totales (Racks)'
        elif tipo_activo == 'plantas':
            context['titulo_contador'] = 'Visitas totales (Plantas)'
        else:
            context['titulo_contador'] = 'Visitas totales (Racks + Plantas)'

        # MTTR: suma de duraciones y cantidad, calculadas por la base de datos
        duracion = ExpressionWrapper(F('hora_fin') - F('hora_inicio'), output_field=DurationField())
        total, cerrados = timedelta(), 0
        for qs in (racks_qs, plantas_qs):
            agg = qs.filter(cerrado=True, hora_fin__isnull=False).aggregate(suma=Sum(duracion), n=Count('id'))
            total += agg['suma'] or timedelta()
            cerrados += agg['n']
        context['mttr_minutos'] = round(total.total_seconds() / 60 / cerrados, 1) if cerrados else None

        # Historial unificado (las 100 visitas más recientes)
        context['historial'] = _historial(racks_qs, plantas_qs, limite=100)

        # Cobertura de preventivos (% PDVs con preventivo — Racks / Plantas)
        cobertura = _calcular_cobertura_preventivos(
            fecha_inicio, fecha_fin, tienda_id or None
        )
        context['cobertura_global'] = cobertura['cobertura_global']
        context['cobertura_por_zona'] = cobertura['cobertura_por_zona']
        context['cobertura_por_tecnico'] = cobertura['cobertura_por_tecnico']
        context['cobertura_desde'] = cobertura['cobertura_desde']
        context['cobertura_hasta'] = cobertura['cobertura_hasta']

        # Contexto para selectores
        tiendas = list(Tienda.objects.all().order_by('nombre'))
        for t in tiendas: t.pk_str = str(t.pk)
        context['tiendas'] = tiendas
        
        context['tienda_seleccionada'] = tienda_id
        context['fecha_inicio_seleccionada'] = fecha_inicio_str
        context['fecha_fin_seleccionada'] = fecha_fin_str
        context['tipo_activo_seleccionado'] = tipo_activo
        return context


class ExportReportesView(GestionRequiredMixin, View):
    """Exporta el historial unificado en CSV."""
    def get(self, request):
        registros = _get_cerrados_merged(request)

        class _Eco:
            def write(self, valor):
                return valor
        writer = csv.writer(_Eco())

        def filas():
            yield '\ufeff'  # BOM: Excel abre bien las tildes
            yield writer.writerow(['Fecha / Hora inicio', 'Técnico', 'Equipo', 'Tienda', 'Tipo Equipo',
                                   'Tipo Actividad', 'Estado', 'Duración (min)'])
            for r in registros:
                tecnico = (r.tecnico.get_full_name() or r.tecnico.username) if r.tecnico else '—'
                es_rack = r.tipo_equipo == 'Rack'
                equipo = r.rack if es_rack else r.planta
                dur = r.duracion_minutos() if es_rack else r.duracion_minutos
                yield writer.writerow([
                    timezone.localtime(r.hora_inicio).strftime('%d/%m/%Y %H:%M') if r.hora_inicio else '',
                    tecnico,
                    equipo.id_qr,
                    equipo.tienda.nombre,
                    r.tipo_equipo,
                    r.get_tipo_actividad_display() if es_rack else 'Revisión Mensual',
                    'Cerrado' if r.cerrado else 'Abierto',
                    dur if r.hora_fin else '—',
                ])

        response = StreamingHttpResponse(filas(), content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="reporte_unificado_sigma.csv"'
        return response
