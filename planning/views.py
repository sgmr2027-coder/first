import calendar
from collections import defaultdict
from datetime import date, datetime, timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from inventory.models import Zona
from users.mixins import SupervisorRequiredMixin, TecnicoRequiredMixin
from users.models import Rol

from . import services
from .forms import AsignarTecnicoForm, CancelarForm, ReprogramarForm
from .models import EstadoOrden, OrdenPreventiva

MESES = [
    '', 'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio',
    'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre',
]
DIAS_SEMANA = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom']


def _parse_mes(valor, hoy):
    try:
        d = datetime.strptime(valor, '%Y-%m').date()
        return d.year, d.month
    except (TypeError, ValueError):
        return hoy.year, hoy.month


def _mes_relativo(anio, mes, delta):
    total = anio * 12 + (mes - 1) + delta
    return total // 12, total % 12 + 1


def _filtrar(qs, params):
    """Aplica filtros comunes (técnico, zona, tipo de equipo, tienda)."""
    tecnico = params.get('tecnico', '').strip()
    zona = params.get('zona', '').strip()
    tipo = params.get('tipo', '').strip()
    if tecnico == 'sin':
        qs = qs.filter(tecnico__isnull=True)
    elif tecnico.isdigit():
        qs = qs.filter(tecnico_id=tecnico)
    if zona.isdigit():
        qs = qs.filter(tienda__zona_id=zona)
    if tipo == 'racks':
        qs = qs.filter(rack__isnull=False)
    elif tipo == 'plantas':
        qs = qs.filter(planta__isnull=False)
    return qs


class CalendarioView(SupervisorRequiredMixin, View):
    """Calendario mensual de preventivos con KPIs de cumplimiento."""

    def get(self, request):
        hoy = timezone.localdate()
        anio, mes = _parse_mes(request.GET.get('mes'), hoy)
        semanas = calendar.Calendar(firstweekday=0).monthdatescalendar(anio, mes)
        inicio, fin = semanas[0][0], semanas[-1][-1]

        base = OrdenPreventiva.objects.select_related(
            'plan', 'rack', 'planta', 'tienda', 'tecnico'
        )
        base = _filtrar(base, request.GET)

        visibles = base.filter(fecha_programada__range=(inicio, fin))
        por_dia = defaultdict(list)
        for orden in visibles:
            por_dia[orden.fecha_programada].append(orden)

        del_mes = [
            o for d, lista in por_dia.items() if d.month == mes for o in lista
        ]
        kpis = services.metricas(del_mes, hoy=hoy)

        # Vencidas de cualquier mes (backlog): lo que el supervisor debe atacar ya.
        backlog = base.vencidas(hoy).order_by('fecha_programada')[:50]

        semanas_ctx = [
            [
                {
                    'fecha': d,
                    'del_mes': d.month == mes,
                    'es_hoy': d == hoy,
                    'ordenes': por_dia.get(d, []),
                }
                for d in semana
            ]
            for semana in semanas
        ]

        prev_a, prev_m = _mes_relativo(anio, mes, -1)
        sig_a, sig_m = _mes_relativo(anio, mes, 1)
        filtros = request.GET.copy()
        filtros.pop('mes', None)

        return render(request, 'planning/calendario.html', {
            'titulo_mes': f'{MESES[mes]} {anio}',
            'mes_actual': f'{anio:04d}-{mes:02d}',
            'mes_anterior': f'{prev_a:04d}-{prev_m:02d}',
            'mes_siguiente': f'{sig_a:04d}-{sig_m:02d}',
            'mes_hoy': f'{hoy.year:04d}-{hoy.month:02d}',
            'query_filtros': filtros.urlencode(),
            'dias_semana': DIAS_SEMANA,
            'semanas': semanas_ctx,
            'kpis': kpis,
            'backlog': backlog,
            'tecnicos': get_user_model().objects.filter(rol=Rol.TECNICO, activo=True).order_by('first_name', 'username'),
            'zonas': Zona.objects.filter(activo=True),
            'f_tecnico': request.GET.get('tecnico', ''),
            'f_zona': request.GET.get('zona', ''),
            'f_tipo': request.GET.get('tipo', ''),
            'hoy': hoy,
        })


class GenerarProgramacionView(SupervisorRequiredMixin, View):
    """POST: genera las órdenes de los próximos 90 días para todos los planes."""

    def post(self, request):
        creadas = services.generar_ordenes()
        if creadas:
            messages.success(request, f'Se programaron {creadas} preventivos nuevos para los próximos 90 días.')
        else:
            messages.info(request, 'La programación ya estaba al día: no hubo preventivos nuevos.')
        destino = request.POST.get('next') or ''
        if not destino.startswith('/'):
            destino = ''
        return redirect(destino or 'planning:calendario')


class OrdenDetalleView(SupervisorRequiredMixin, View):
    """Detalle de una orden + acciones (reprogramar, reasignar, cancelar)."""

    def _contexto(self, orden, **forms):
        return {
            'orden': orden,
            'form_reprogramar': forms.get('form_reprogramar') or ReprogramarForm(initial={'fecha': orden.fecha_programada}),
            'form_asignar': forms.get('form_asignar') or AsignarTecnicoForm(initial={'tecnico': orden.tecnico_id}),
            'form_cancelar': forms.get('form_cancelar') or CancelarForm(),
            'historial': (
                OrdenPreventiva.objects
                .filter(plan=orden.plan)
                .exclude(pk=orden.pk)
                .order_by('-fecha_programada')[:6]
            ),
        }

    def get(self, request, orden_id):
        orden = get_object_or_404(
            OrdenPreventiva.objects.select_related('plan', 'rack', 'planta', 'tienda', 'tecnico'),
            pk=orden_id,
        )
        return render(request, 'planning/orden_detalle.html', self._contexto(orden))

    def post(self, request, orden_id):
        orden = get_object_or_404(OrdenPreventiva.objects.select_related('plan'), pk=orden_id)
        accion = request.POST.get('accion')
        forms = {}
        try:
            if accion == 'reprogramar':
                form = ReprogramarForm(request.POST)
                forms['form_reprogramar'] = form
                if form.is_valid():
                    services.reprogramar(orden, form.cleaned_data['fecha'], form.cleaned_data['motivo'], request.user)
                    messages.success(request, 'Orden reprogramada.')
                    return redirect('planning:orden', orden_id=orden.pk)
            elif accion == 'asignar':
                form = AsignarTecnicoForm(request.POST)
                forms['form_asignar'] = form
                if form.is_valid():
                    services.asignar_tecnico(orden, form.cleaned_data['tecnico'], request.user)
                    messages.success(request, 'Técnico asignado.')
                    return redirect('planning:orden', orden_id=orden.pk)
            elif accion == 'cancelar':
                form = CancelarForm(request.POST)
                forms['form_cancelar'] = form
                if form.is_valid():
                    services.cancelar(orden, form.cleaned_data['motivo'], request.user)
                    messages.warning(request, 'Orden cancelada.')
                    return redirect('planning:orden', orden_id=orden.pk)
        except ValueError as e:
            messages.error(request, str(e))
            return redirect('planning:orden', orden_id=orden.pk)
        return render(request, 'planning/orden_detalle.html', self._contexto(orden, **forms))


class MiAgendaView(TecnicoRequiredMixin, View):
    """Agenda del técnico: vencidas, hoy y próximos 14 días."""

    def get(self, request):
        hoy = timezone.localdate()
        mias = (
            OrdenPreventiva.objects
            .filter(tecnico=request.user)
            .select_related('plan', 'rack', 'planta', 'tienda')
        )
        abiertas = mias.abiertas()
        vencidas = abiertas.filter(fecha_limite__lt=hoy).order_by('fecha_programada')
        en_curso = abiertas.filter(estado=EstadoOrden.EN_EJECUCION)
        hoy_lista = abiertas.filter(fecha_programada__lte=hoy, fecha_limite__gte=hoy).exclude(
            estado=EstadoOrden.EN_EJECUCION
        )
        proximas = abiertas.filter(
            fecha_programada__gt=hoy, fecha_programada__lte=hoy + timedelta(days=14)
        ).exclude(estado=EstadoOrden.EN_EJECUCION)

        inicio_mes = hoy.replace(day=1)
        fin_mes = date(hoy.year, hoy.month, calendar.monthrange(hoy.year, hoy.month)[1])
        kpis = services.metricas(mias.filter(fecha_programada__range=(inicio_mes, fin_mes)), hoy=hoy)

        return render(request, 'planning/mi_agenda.html', {
            'vencidas': vencidas,
            'en_curso': en_curso,
            'hoy_lista': hoy_lista,
            'proximas': proximas,
            'kpis': kpis,
            'hoy': hoy,
        })
