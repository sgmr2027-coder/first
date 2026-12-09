import calendar
import csv
from datetime import date, datetime
from io import StringIO
from itertools import chain

from django.db.models import Avg, F, ExpressionWrapper, DurationField, Count, Q
from django.http import HttpResponse
from django.utils import timezone
from django.views.generic import TemplateView, View

from users.mixins import GestionRequiredMixin
from inventory.models import Tienda, RegistroPlanta
from operations.models import RegistroActividad
from planning.models import EstadoOrden, OrdenPreventiva


def _get_cerrados_merged(request):
    """Obtiene y une los registros cerrados de Racks y Plantas aplicándoles filtros."""
    tienda_id = request.GET.get('tienda', '').strip()
    fecha_inicio_str = request.GET.get('fecha_inicio', '').strip()
    fecha_fin_str = request.GET.get('fecha_fin', '').strip()
    tipo_activo = request.GET.get('tipo_activo', 'todos')
    
    fecha_inicio = None
    fecha_fin = None
    try:
        if fecha_inicio_str:
            fecha_inicio = datetime.strptime(fecha_inicio_str, '%Y-%m-%d').date()
        if fecha_fin_str:
            fecha_fin = datetime.strptime(fecha_fin_str, '%Y-%m-%d').date()
    except ValueError:
        pass

    qs_racks = RegistroActividad.objects.none()
    qs_plantas = RegistroPlanta.objects.none()

    if tipo_activo in ['todos', 'racks']:
        qs_racks = RegistroActividad.objects.all().select_related('rack', 'rack__tienda', 'tecnico')
        if tienda_id:
            qs_racks = qs_racks.filter(rack__tienda_id=tienda_id)
        if fecha_inicio:
            qs_racks = qs_racks.filter(hora_inicio__date__gte=fecha_inicio)
        if fecha_fin:
            qs_racks = qs_racks.filter(hora_inicio__date__lte=fecha_fin)
        
        # Marcamos el tipo para el template
        for r in qs_racks: r.tipo_equipo = 'Rack'

    if tipo_activo in ['todos', 'plantas']:
        qs_plantas = RegistroPlanta.objects.all().select_related('planta', 'planta__tienda', 'tecnico')
        if tienda_id:
            qs_plantas = qs_plantas.filter(planta__tienda_id=tienda_id)
        if fecha_inicio:
            qs_plantas = qs_plantas.filter(hora_inicio__date__gte=fecha_inicio)
        if fecha_fin:
            qs_plantas = qs_plantas.filter(hora_inicio__date__lte=fecha_fin)
            
        # Marcamos el tipo para el template
        for p in qs_plantas: p.tipo_equipo = 'Planta'

    merged = sorted(
        chain(qs_racks, qs_plantas),
        key=lambda x: x.hora_inicio,
        reverse=True
    )
    return merged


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
        tienda_id = request.GET.get('tienda', '').strip()
        fecha_inicio_str = request.GET.get('fecha_inicio', '').strip()
        fecha_fin_str = request.GET.get('fecha_fin', '').strip()
        tipo_activo = request.GET.get('tipo_activo', 'todos')
        
        fecha_inicio = None
        fecha_fin = None
        try:
            if fecha_inicio_str:
                fecha_inicio = datetime.strptime(fecha_inicio_str, '%Y-%m-%d').date()
            if fecha_fin_str:
                fecha_fin = datetime.strptime(fecha_fin_str, '%Y-%m-%d').date()
        except ValueError:
            pass

        # Querysets
        racks_qs = RegistroActividad.objects.all()
        plantas_qs = RegistroPlanta.objects.all()

        if tienda_id:
            racks_qs = racks_qs.filter(rack__tienda_id=tienda_id)
            plantas_qs = plantas_qs.filter(planta__tienda_id=tienda_id)
        
        if fecha_inicio:
            racks_qs = racks_qs.filter(hora_inicio__date__gte=fecha_inicio)
            plantas_qs = plantas_qs.filter(hora_inicio__date__gte=fecha_inicio)
        if fecha_fin:
            racks_qs = racks_qs.filter(hora_inicio__date__lte=fecha_fin)
            plantas_qs = plantas_qs.filter(hora_inicio__date__lte=fecha_fin)
            
        if tipo_activo == 'racks':
            plantas_qs = plantas_qs.none()
        elif tipo_activo == 'plantas':
            racks_qs = racks_qs.none()

        # Conteos
        conteo_racks = racks_qs.count()
        conteo_plantas = plantas_qs.count()
        context['visitas_conteo'] = conteo_racks + conteo_plantas
        
        if tipo_activo == 'racks':
            context['titulo_contador'] = 'Visitas Totales (Racks)'
        elif tipo_activo == 'plantas':
            context['titulo_contador'] = 'Visitas Totales (Plantas)'
        else:
            context['titulo_contador'] = 'Visitas Totales (Racks + Plantas)'

        # MTTR (Unificado)
        duracion_expr = ExpressionWrapper(F('hora_fin') - F('hora_inicio'), output_field=DurationField())
        
        racks_cerrados = racks_qs.filter(cerrado=True, hora_fin__isnull=False).annotate(dur=duracion_expr)
        plantas_cerradas = plantas_qs.filter(cerrado=True, hora_fin__isnull=False).annotate(dur=duracion_expr)
        
        total_minutos = 0
        total_cerrados = 0
        
        for r in racks_cerrados:
            if r.dur:
                total_minutos += r.dur.total_seconds() / 60
                total_cerrados += 1
        for p in plantas_cerradas:
            if p.dur:
                total_minutos += p.dur.total_seconds() / 60
                total_cerrados += 1
        
        context['mttr_minutos'] = round(total_minutos / total_cerrados, 1) if total_cerrados > 0 else None

        # Historial unificado
        context['historial'] = _get_cerrados_merged(request)[:100]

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
        buffer = StringIO()
        writer = csv.writer(buffer)
        writer.writerow(['Fecha / Hora inicio', 'Técnico', 'Equipo', 'Tienda', 'Tipo Equipo', 'Tipo Actividad', 'Estado', 'Duración (min)'])
        
        for r in registros:
            tecnico = (r.tecnico.get_full_name() or r.tecnico.username) if r.tecnico else '—'
            es_rack = getattr(r, 'tipo_equipo', '') == 'Rack'
            
            equipo = r.rack.id_qr if es_rack else r.planta.id_qr
            tienda = r.rack.tienda.nombre if es_rack else r.planta.tienda.nombre
            tipo_act = r.get_tipo_actividad_display() if es_rack else 'Revisión Mensual'
            
            # Manejo seguro del método duracion_minutos vs la property duracion_minutos
            # RegistroActividad usa un método en _models.py o un helper? 
            # Ivan usó @property def duracion_minutos en RegistroPlanta!
            # Mientras que en RegistroActividad era un método o no existía.
            if es_rack:
                dur = r.duracion_minutos() if hasattr(r.duracion_minutos, '__call__') else r.duracion_minutos
            else:
                dur = r.duracion_minutos
                
            writer.writerow([
                r.hora_inicio.strftime('%d/%m/%Y %H:%M') if r.hora_inicio else '',
                tecnico,
                equipo,
                tienda,
                r.tipo_equipo,
                tipo_act,
                'Cerrado' if r.cerrado else 'Abierto',
                dur if r.hora_fin else '—',
            ])
            
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="reporte_unificado_sgmr.csv"'
        return response
