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
from users.zonas import limitar_a_zonas
from inventory.models import Rack, Tienda, RegistroPlanta
from operations.models import RegistroActividad, VisitaAires
from planning.models import EstadoOrden, OrdenPreventiva
from servicios.views import resumen_reportes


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


def _registros(usuario, tienda_id, fecha_inicio, fecha_fin, tipo_activo):
    """Querysets (sin evaluar) de visitas de refrigeración, de plantas y de aires con los filtros aplicados.
    El primero trae racks y unidades 1 a 1 (mismo modelo de registro).

    Las fechas se filtran como rango de fecha-hora (no con __date) para que la
    base de datos use el índice de hora_inicio.
    """
    racks = limitar_a_zonas(RegistroActividad.objects.all(), usuario, 'rack__tienda__zona_id')
    plantas = limitar_a_zonas(RegistroPlanta.objects.all(), usuario, 'planta__tienda__zona_id')
    aires = limitar_a_zonas(VisitaAires.objects.all(), usuario)
    if tienda_id:
        aires = aires.filter(tienda_id=tienda_id)
        racks = racks.filter(rack__tienda_id=tienda_id)
        plantas = plantas.filter(planta__tienda_id=tienda_id)
    if fecha_inicio:
        desde = timezone.make_aware(datetime.combine(fecha_inicio, time.min))
        racks, plantas = racks.filter(hora_inicio__gte=desde), plantas.filter(hora_inicio__gte=desde)
        aires = aires.filter(hora_inicio__gte=desde)
    if fecha_fin:
        hasta = timezone.make_aware(datetime.combine(fecha_fin + timedelta(days=1), time.min))
        racks, plantas = racks.filter(hora_inicio__lt=hasta), plantas.filter(hora_inicio__lt=hasta)
        aires = aires.filter(hora_inicio__lt=hasta)
    if tipo_activo in ('racks', 'unidades'):
        clase = Rack.Clase.RACK if tipo_activo == 'racks' else Rack.Clase.UNIDAD
        racks, plantas, aires = racks.filter(rack__clase=clase), plantas.none(), aires.none()
    elif tipo_activo == 'plantas':
        racks, aires = racks.none(), aires.none()
    elif tipo_activo == 'aires':
        racks, plantas = racks.none(), plantas.none()
    return racks, plantas, aires


# Campos que usan la tabla del historial y el CSV (evita traer los checklists completos).
_CAMPOS_TECNICO = ('tecnico__id', 'tecnico__username', 'tecnico__first_name', 'tecnico__last_name',
                   'tecnico__nombre_completo')


def _historial(racks, plantas, aires, limite=None):
    """Visitas de racks, unidades 1 a 1, plantas y aires, de la más reciente a la más antigua.

    Cada tabla se ordena (y se limita) en la base de datos y luego se intercalan
    sin cargar todo en memoria.
    """
    racks = (racks.select_related('rack__tienda', 'tecnico').order_by('-hora_inicio')
             .only('id', 'hora_inicio', 'hora_fin', 'cerrado', 'tipo_actividad',
                   'rack__id_qr', 'rack__clase', 'rack__tienda__nombre', *_CAMPOS_TECNICO))
    plantas = (plantas.select_related('planta__tienda', 'tecnico').order_by('-hora_inicio')
               .only('id', 'hora_inicio', 'hora_fin', 'cerrado', 'fecha',
                     'planta__id_qr', 'planta__tienda__nombre', *_CAMPOS_TECNICO))
    aires = (aires.select_related('tienda', 'tecnico').order_by('-hora_inicio')
             .annotate(n_aires=Count('revisiones'))
             .only('id', 'hora_inicio', 'hora_fin', 'cerrado', 'tienda__nombre', *_CAMPOS_TECNICO))
    if limite:
        racks, plantas, aires = racks[:limite], plantas[:limite], aires[:limite]

    def marcar(qs, clase):
        for r in qs.iterator(chunk_size=500) if not limite else qs:
            r.es_planta, r.es_aire = clase == 'planta', clase == 'aire'
            if clase == 'rack':
                r.tipo_equipo = r.rack.nombre_tipo
            else:
                r.tipo_equipo = 'Planta' if r.es_planta else 'Aires acondicionados'
            yield r

    unidos = heapq.merge(marcar(racks, 'rack'), marcar(plantas, 'planta'), marcar(aires, 'aire'),
                         key=lambda r: r.hora_inicio, reverse=True)
    return list(islice(unidos, limite)) if limite else unidos


def _get_cerrados_merged(request, limite=None):
    """Historial unificado de racks, plantas y aires con los filtros de la petición."""
    return _historial(*_registros(request.user, *_filtros(request)), limite=limite)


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


def _calcular_cobertura_preventivos(usuario, fecha_inicio, fecha_fin, tienda_id=None):
    """
    Cumplimiento de preventivos según la PROGRAMACIÓN de los coordinadores:
    se compara lo completado contra los preventivos programados (tickets MP-T)
    del periodo, separado en Racks, Unidades 1 a 1, Plantas y Aires, en total, por zona y por el
    técnico asignado a cada preventivo. Sin fechas, se usa el mes en curso.
    """
    hoy = timezone.localdate()
    if not fecha_inicio and not fecha_fin:
        fecha_inicio = hoy.replace(day=1)
        fecha_fin = date(hoy.year, hoy.month, calendar.monthrange(hoy.year, hoy.month)[1])

    qs = limitar_a_zonas(OrdenPreventiva.objects.filter(reemplazada=False), usuario)
    qs = qs.select_related('tienda__zona', 'tecnico', 'rack')
    if fecha_inicio:
        qs = qs.filter(fecha_programada__gte=fecha_inicio)
    if fecha_fin:
        qs = qs.filter(fecha_programada__lte=fecha_fin)
    if tienda_id:
        qs = qs.filter(tienda_id=tienda_id)
    ordenes = list(qs)
    CATEGORIAS = ('racks', 'unidades', 'plantas', 'aires')

    def categoria(o):
        if o.aire_id:
            return 'aires'
        if not o.rack_id:
            return 'plantas'
        return 'unidades' if o.rack.es_unidad else 'racks'

    cobertura_global = {c: _resumen([o for o in ordenes if categoria(o) == c], hoy) for c in CATEGORIAS}

    def agrupar(clave, etiqueta):
        grupos = {}
        for o in ordenes:
            g = grupos.setdefault(clave(o), {'nombre': etiqueta(o), **{c: [] for c in CATEGORIAS}})
            g[categoria(o)].append(o)
        filas = []
        for k, g in grupos.items():
            fila = {'clave': k, 'nombre': g['nombre']}
            for c in CATEGORIAS:
                r = _resumen(g[c], hoy)
                for dato in ('total', 'hechos', 'pct', 'programados', 'vencidos'):
                    fila[f'{c}_{dato}'] = r[dato]
            filas.append(fila)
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
        # La columna de unidades solo se muestra si hay alguna programada en el periodo.
        'hay_unidades': bool(cobertura_global['unidades']['programados']),
        'hay_aires': bool(cobertura_global['aires']['programados']),
        'cobertura_por_zona': por_zona,
        'cobertura_por_tecnico': por_tecnico,
        'cobertura_desde': fecha_inicio,
        'cobertura_hasta': fecha_fin,
    }


class DashboardView(GestionRequiredMixin, TemplateView):
    """Dashboard premium: Visitas totales, MTTR, filtros y soporte para Racks, Unidades 1 a 1 y Plantas."""
    template_name = 'analytics/dashboard.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        request = self.request

        # Filtros (GET)
        tienda_id, fecha_inicio, fecha_fin, tipo_activo = _filtros(request)
        fecha_inicio_str = fecha_inicio.isoformat() if fecha_inicio else ''
        fecha_fin_str = fecha_fin.isoformat() if fecha_fin else ''
        racks_qs, plantas_qs, aires_qs = _registros(request.user, tienda_id, fecha_inicio, fecha_fin, tipo_activo)

        # Conteos
        context['visitas_conteo'] = racks_qs.count() + plantas_qs.count() + aires_qs.count()
        if tipo_activo == 'racks':
            context['titulo_contador'] = 'Visitas totales (Racks)'
        elif tipo_activo == 'unidades':
            context['titulo_contador'] = 'Visitas totales (Unidades 1 a 1)'
        elif tipo_activo == 'plantas':
            context['titulo_contador'] = 'Visitas totales (Plantas)'
        elif tipo_activo == 'aires':
            context['titulo_contador'] = 'Visitas totales (Aires acondicionados)'
        else:
            context['titulo_contador'] = 'Visitas totales (todos los equipos)'

        # MTTR: suma de duraciones y cantidad, calculadas por la base de datos
        duracion = ExpressionWrapper(F('hora_fin') - F('hora_inicio'), output_field=DurationField())
        total, cerrados = timedelta(), 0
        for qs in (racks_qs, plantas_qs, aires_qs):
            agg = qs.filter(cerrado=True, hora_fin__isnull=False).aggregate(suma=Sum(duracion), n=Count('id'))
            total += agg['suma'] or timedelta()
            cerrados += agg['n']
        context['mttr_minutos'] = round(total.total_seconds() / 60 / cerrados, 1) if cerrados else None

        # Historial unificado (las 100 visitas más recientes)
        context['historial'] = _historial(racks_qs, plantas_qs, aires_qs, limite=100)

        # Cobertura de preventivos (% PDVs con preventivo — Racks / Plantas)
        cobertura = _calcular_cobertura_preventivos(
            request.user, fecha_inicio, fecha_fin, tienda_id or None
        )
        context['cobertura_global'] = cobertura['cobertura_global']
        context['hay_unidades'] = cobertura['hay_unidades']
        context['hay_aires'] = cobertura['hay_aires']
        # Ancho de las tarjetas y de la fila vacía según cuántos tipos se muestran.
        tarjetas = 2 + cobertura['hay_unidades'] + cobertura['hay_aires']
        context['ancho_tarjeta'] = {2: 'col-md-6', 3: 'col-md-4', 4: 'col-sm-6 col-lg-3'}[tarjetas]
        context['columnas_cobertura'] = 1 + 2 * tarjetas
        context['cobertura_por_zona'] = cobertura['cobertura_por_zona']
        context['cobertura_por_tecnico'] = cobertura['cobertura_por_tecnico']
        context['cobertura_desde'] = cobertura['cobertura_desde']
        context['cobertura_hasta'] = cobertura['cobertura_hasta']

        # Aceite y trampas: tarjeta aparte, sin sumar a la cobertura de preventivos.
        context['servicios'] = resumen_reportes(request.user, fecha_inicio, fecha_fin, tienda_id or None)

        # Contexto para selectores
        tiendas = list(limitar_a_zonas(Tienda.objects.all(), request.user, 'zona_id').order_by('nombre'))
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
                tecnico = r.tecnico.nombre_visible if r.tecnico else '—'
                es_rack = not (r.es_planta or r.es_aire)  # registro de refrigeración (rack o unidad)
                dur = r.duracion_minutos() if es_rack else r.duracion_minutos
                if r.es_aire:
                    equipo, tienda, actividad = f'{r.n_aires} aires', r.tienda.nombre, 'Preventivo'
                else:
                    eq = r.rack if es_rack else r.planta
                    equipo, tienda = eq.id_qr, eq.tienda.nombre
                    actividad = r.get_tipo_actividad_display() if es_rack else 'Revisión Mensual'
                yield writer.writerow([
                    timezone.localtime(r.hora_inicio).strftime('%d/%m/%Y %H:%M') if r.hora_inicio else '',
                    tecnico,
                    equipo,
                    tienda,
                    r.tipo_equipo,
                    actividad,
                    'Cerrado' if r.cerrado else 'Abierto',
                    dur if r.hora_fin else '—',
                ])

        response = StreamingHttpResponse(filas(), content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="reporte_unificado_sigma.csv"'
        return response
