import calendar
import csv
import heapq
from datetime import date, datetime, time, timedelta
from itertools import islice
from urllib.parse import parse_qsl

from django.db.models import F, ExpressionWrapper, DurationField, Count, Sum
from django.http import JsonResponse, StreamingHttpResponse
from django.urls import reverse
from django.utils import timezone
from django.views.generic import TemplateView, View

from firmas.services import marcar_firmas, pendientes_de
from users.mixins import GestionRequiredMixin
from users.zonas import ids_de_zona, limitar_a_zonas
from planning.models import EstadoOrden, OrdenPreventiva
from servicios.models import TipoServicio
from servicios.views import _celda, _hay_pdf, resumen_reportes

from .filtros import TIPOS, leer_filtros, registros


# Campos que usan la tabla del historial y el CSV (evita traer los checklists completos).
_CAMPOS_TECNICO = ('tecnico__id', 'tecnico__username', 'tecnico__first_name', 'tecnico__last_name',
                   'tecnico__nombre_completo')


def _historial(regs, limite=None):
    """Visitas de racks, unidades 1 a 1, plantas y aires y trabajos de aceite y trampas,
    de la más reciente a la más antigua.

    Cada tabla se ordena (y se limita) en la base de datos y luego se intercalan
    sin cargar todo en memoria.
    """
    racks = (regs.racks.select_related('rack__tienda__zona', 'tecnico').order_by('-hora_inicio')
             .only('id', 'hora_inicio', 'hora_fin', 'cerrado', 'tipo_actividad',
                   'rack__id_qr', 'rack__clase', 'rack__tienda__nombre', 'rack__tienda__zona__nombre', *_CAMPOS_TECNICO))
    plantas = (regs.plantas.select_related('planta__tienda__zona', 'tecnico').order_by('-hora_inicio')
               .only('id', 'hora_inicio', 'hora_fin', 'cerrado', 'fecha',
                     'planta__id_qr', 'planta__tienda__nombre', 'planta__tienda__zona__nombre', *_CAMPOS_TECNICO))
    aires = (regs.aires.select_related('tienda__zona', 'tecnico').order_by('-hora_inicio')
             .annotate(n_aires=Count('revisiones'))
             .only('id', 'hora_inicio', 'hora_fin', 'cerrado', 'tienda__nombre', 'tienda__zona__nombre', *_CAMPOS_TECNICO))

    def servicios(qs, orden):
        return (qs.select_related('tienda__zona', 'empresa', 'tecnico').annotate(n_items=Count('items'))
                .defer('datos', 'observaciones', 'notas').order_by(orden, '-pk'))

    tablas = {'rack': racks, 'planta': plantas, 'aire': aires,
              'interna': servicios(regs.internas, '-iniciada_en'),
              'externa': servicios(regs.externas, '-fecha_realizada')}
    if limite:
        tablas = {clase: qs[:limite] for clase, qs in tablas.items()}

    def marcar(qs, clase):
        for r in qs.iterator(chunk_size=500) if not limite else qs:
            r.es_planta, r.es_aire = clase == 'planta', clase == 'aire'
            r.es_servicio = clase in ('interna', 'externa')
            if r.es_servicio:
                _marcar_servicio(r, externa=clase == 'externa')
            else:
                if clase == 'rack':
                    r.tipo_equipo, r.duracion = r.rack.nombre_tipo, r.duracion_minutos()
                else:
                    r.tipo_equipo = 'Planta' if r.es_planta else 'Aires acondicionados'
                    r.duracion = r.duracion_minutos
                r.responsable = r.tecnico.nombre_visible if r.tecnico else '—'
            yield r

    unidos = heapq.merge(*(marcar(qs, clase) for clase, qs in tablas.items()),
                         key=lambda r: r.hora_inicio, reverse=True)
    return list(islice(unidos, limite)) if limite else unidos


def _marcar_servicio(orden, externa):
    """Deja en una OrdenServicio lo que la tabla y el CSV leen de cada fila."""
    # En los externos solo hay fecha: la medianoche sirve para intercalar, no se muestra.
    orden.solo_fecha = externa
    orden.hora_inicio = (timezone.make_aware(datetime.combine(orden.fecha_realizada, time.min))
                         if externa else orden.iniciada_en)
    orden.duracion = (None if externa or not (orden.completada and orden.completada_en)
                      else round((orden.completada_en - orden.iniciada_en).total_seconds() / 60))
    orden.tipo_equipo = orden.get_tipo_display()
    orden.actividad = 'Cambio de aceite' if orden.tipo == TipoServicio.ACEITE else 'Mantenimiento'
    orden.responsable = orden.asignado
    orden.hay_pdf = _hay_pdf(orden)


def _marcar_informe(fila):
    """Dirección del PDF de la fila ('' si no tiene informe) y texto que la identifica."""
    if fila.es_servicio:
        ruta = 'servicios:pdf' if fila.hay_pdf else None
        equipo, tienda = fila.tipo_equipo, fila.tienda.nombre
    elif fila.es_aire:
        ruta = 'operations:pdf_aires' if fila.cerrado else None
        equipo, tienda = 'aires acondicionados', fila.tienda.nombre
    else:
        ruta = ('operations:pdf_planta' if fila.es_planta else 'operations:pdf_rack') if fila.cerrado else None
        eq = fila.planta if fila.es_planta else fila.rack
        equipo, tienda = eq.id_qr, eq.tienda.nombre
    fila.url_pdf = reverse(ruta, args=[fila.pk]) if ruta else ''
    fila.descripcion = f'{equipo}, {tienda}, {timezone.localtime(fila.hora_inicio):%d/%m/%Y}'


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


def _calcular_cobertura_preventivos(usuario, fecha_inicio, fecha_fin, tienda_id=None, zona_id=None,
                                    responsable=''):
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
    if zona_id:
        qs = qs.filter(tienda__zona_id__in=ids_de_zona(zona_id))
    if responsable:
        # Los preventivos solo se asignan a técnicos: una empresa no tiene ninguno.
        clase, _, pk = responsable.partition(':')
        qs = qs.filter(tecnico_id=pk) if clase == 't' else qs.none()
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

        filtros, opciones = leer_filtros(request)
        regs = registros(request.user, filtros)

        # Conteos
        context['visitas_conteo'] = sum(qs.count() for qs in regs)
        context['titulo_contador'] = f'Visitas totales ({TIPOS[filtros.tipo_activo]})'

        # MTTR: suma de duraciones y cantidad, calculadas por la base de datos.
        # Los trabajos externos no entran: de ellos solo se sabe la fecha.
        tiempos = [(qs.filter(cerrado=True, hora_fin__isnull=False), F('hora_fin') - F('hora_inicio'))
                   for qs in (regs.racks, regs.plantas, regs.aires)]
        tiempos.append((regs.internas.filter(estado=EstadoOrden.COMPLETADA, completada_en__isnull=False),
                        F('completada_en') - F('iniciada_en')))
        total, cerrados = timedelta(), 0
        for qs, resta in tiempos:
            agg = qs.aggregate(suma=Sum(ExpressionWrapper(resta, output_field=DurationField())), n=Count('id'))
            total += agg['suma'] or timedelta()
            cerrados += agg['n']
        context['mttr_minutos'] = round(total.total_seconds() / 60 / cerrados, 1) if cerrados else None

        # Historial unificado (las 100 visitas más recientes)
        historial = _historial(regs, limite=100)
        marcar_firmas(historial, request.user)
        for fila in historial:
            _marcar_informe(fila)
        context['historial'] = historial
        context['hay_mas'] = context['visitas_conteo'] > len(historial)
        context['pendientes_mios'] = sum(qs.count() for qs in pendientes_de(request.user).values())

        # Cobertura de preventivos (% PDVs con preventivo — Racks / Plantas)
        cobertura = _calcular_cobertura_preventivos(
            request.user, filtros.fecha_inicio, filtros.fecha_fin, filtros.tienda or None, filtros.zona or None,
            filtros.responsable,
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
        context['servicios'] = resumen_reportes(request.user, filtros.fecha_inicio, filtros.fecha_fin,
                                                filtros.tienda or None, filtros.zona or None, filtros.responsable)

        # Selectores
        context['zonas'] = opciones.zonas
        context['tiendas'] = opciones.tiendas
        context['tecnicos'] = opciones.tecnicos
        context['contratistas'] = opciones.contratistas
        context['zona_seleccionada'] = filtros.zona
        context['tienda_seleccionada'] = filtros.tienda
        context['responsable_seleccionado'] = filtros.responsable
        context['fecha_inicio_seleccionada'] = filtros.fecha_inicio.isoformat() if filtros.fecha_inicio else ''
        context['fecha_fin_seleccionada'] = filtros.fecha_fin.isoformat() if filtros.fecha_fin else ''
        context['tipo_activo_seleccionado'] = filtros.tipo_activo
        context['query_filtros'] = filtros.query()
        context['firma_seleccionada'] = filtros.firma
        # El filtro de firma conserva los demás: van como campos ocultos de su propio formulario.
        context['otros_filtros'] = [(k, v) for k, v in parse_qsl(filtros.query()) if k != 'firma']
        return context


class OpcionesView(GestionRequiredMixin, View):
    """Tiendas y responsables que aplican a los filtros, para actualizar los selectores sin recargar."""
    def get(self, request):
        _, opciones = leer_filtros(request)

        def lista(pares):
            return [{'valor': valor, 'nombre': nombre} for valor, nombre in pares]

        return JsonResponse({
            'tiendas': lista((str(t.pk), t.nombre) for t in opciones.tiendas),
            'tecnicos': lista(opciones.tecnicos),
            'contratistas': lista(opciones.contratistas),
        })


class ExportReportesView(GestionRequiredMixin, View):
    """Exporta el historial unificado en CSV."""
    def get(self, request):
        filtros, _ = leer_filtros(request)
        historial = _historial(registros(request.user, filtros))

        class _Eco:
            def write(self, valor):
                return valor
        writer = csv.writer(_Eco())

        def filas():
            yield '\ufeff'  # BOM: Excel abre bien las tildes
            yield writer.writerow(['Fecha / Hora inicio', 'Responsable', 'Equipo', 'Tienda', 'Zona', 'Tipo Equipo',
                                   'Tipo Actividad', 'Estado', 'Duración (min)'])
            for r in historial:
                if r.es_servicio:
                    equipo = f'{r.n_items} equipo{"" if r.n_items == 1 else "s"}'
                    tienda, actividad = r.tienda, r.actividad
                elif r.es_aire:
                    equipo, tienda, actividad = f'{r.n_aires} aires', r.tienda, 'Preventivo'
                else:
                    eq = r.planta if r.es_planta else r.rack
                    equipo, tienda = eq.id_qr, eq.tienda
                    actividad = 'Revisión Mensual' if r.es_planta else r.get_tipo_actividad_display()
                if r.es_servicio and r.solo_fecha:
                    inicio = f'{r.fecha_realizada:%d/%m/%Y}'
                else:
                    inicio = (timezone.localtime(r.hora_inicio).strftime('%d/%m/%Y %H:%M')
                              if r.hora_inicio else '')
                yield writer.writerow([
                    inicio,
                    _celda(r.responsable),
                    _celda(equipo),
                    _celda(tienda.nombre),
                    _celda(tienda.zona.nombre if tienda.zona else 'Sin zona'),
                    r.tipo_equipo,
                    actividad,
                    'Cerrado' if r.cerrado else 'Abierto',
                    '—' if r.duracion is None else r.duracion,
                ])

        response = StreamingHttpResponse(filas(), content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="reporte_unificado_sigma.csv"'
        return response
