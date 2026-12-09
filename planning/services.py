"""
Lógica de negocio de la programación de preventivos.

Puntos de entrada principales:
- generar_ordenes(): crea las ocurrencias futuras de todos los planes activos
  (idempotente; se puede correr a diario por cron o desde el calendario).
- vincular_inicio_* / vincular_cierre_*: enganchan la ejecución en campo
  (escáner → check-in → cierre) con la orden programada.
- reprogramar() / cancelar() / asignar_tecnico(): acciones del supervisor.
- metricas(): KPIs de cumplimiento para el calendario.
"""
import calendar
from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone

from inventory.models import AsignacionTecnico
from operations.models import TipoActividad

from .models import (
    ESTADOS_ABIERTOS,
    PASO_FRECUENCIA,
    EstadoOrden,
    OrdenPreventiva,
    PlanMantenimiento,
)

HORIZONTE_DIAS_DEFECTO = 90
_MAX_OCURRENCIAS_POR_CORRIDA = 400  # salvaguarda (semanal ≈ 52/año)


# ─────────────────────────────────────────────────────────────────────────────
# Cálculo de fechas
# ─────────────────────────────────────────────────────────────────────────────

def _sumar_meses(base, meses):
    """Suma meses conservando el día de `base`; si no existe usa el último del mes."""
    total = base.month - 1 + meses
    anio = base.year + total // 12
    mes = total % 12 + 1
    dia = min(base.day, calendar.monthrange(anio, mes)[1])
    return date(anio, mes, dia)


def fecha_ocurrencia(plan, n, ajustar=True):
    """Fecha de la ocurrencia n (0 = fecha_inicio). Siempre se calcula desde la
    fecha de inicio para que no se acumule desfase (31 ene → 28 feb → 31 mar)."""
    unidad, paso = PASO_FRECUENCIA[plan.frecuencia]
    if unidad == 'dias':
        fecha = plan.fecha_inicio + timedelta(days=paso * n)
    else:
        fecha = _sumar_meses(plan.fecha_inicio, paso * n)
    if ajustar and plan.evitar_domingos and fecha.weekday() == 6:
        fecha += timedelta(days=1)
    return fecha


def _primera_ocurrencia_desde(plan, desde):
    """Índice n de la primera ocurrencia (sin ajustar) con fecha >= desde."""
    if plan.fecha_inicio >= desde:
        return 0
    unidad, paso = PASO_FRECUENCIA[plan.frecuencia]
    if unidad == 'dias':
        dias = (desde - plan.fecha_inicio).days
        n = dias // paso
    else:
        meses = (desde.year - plan.fecha_inicio.year) * 12 + desde.month - plan.fecha_inicio.month
        n = max(meses // paso - 1, 0)
    while fecha_ocurrencia(plan, n, ajustar=False) < desde:
        n += 1
    return n


def tecnico_para(plan):
    """Técnico del plan o, si no tiene, el asignado a la tienda en esa especialidad."""
    if plan.tecnico_id:
        return plan.tecnico
    asignacion = (
        AsignacionTecnico.objects
        .filter(tienda=plan.tienda, especialidad=plan.especialidad, activo=True, tecnico__activo=True)
        .select_related('tecnico')
        .order_by('id')
        .first()
    )
    return asignacion.tecnico if asignacion else None


# ─────────────────────────────────────────────────────────────────────────────
# Generación
# ─────────────────────────────────────────────────────────────────────────────

def generar_ordenes_plan(plan, hasta, hoy=None):
    """Crea las órdenes del plan entre hoy y `hasta`. Devuelve cuántas creó."""
    hoy = hoy or timezone.localdate()
    if not plan.activo:
        return 0

    # Se continúa después de la última ocurrencia ya generada (nunca se
    # rellenan fechas pasadas: eso solo crearía vencidas artificiales).
    ultima = plan.ordenes.order_by('-fecha_original').values_list('fecha_original', flat=True).first()
    desde = hoy if ultima is None else max(hoy, ultima + timedelta(days=1))
    n = _primera_ocurrencia_desde(plan, desde)

    tecnico = tecnico_para(plan)
    nuevas = []
    for _ in range(_MAX_OCURRENCIAS_POR_CORRIDA):
        original = fecha_ocurrencia(plan, n, ajustar=False)
        if original > hasta:
            break
        programada = fecha_ocurrencia(plan, n)
        nuevas.append(OrdenPreventiva(
            plan=plan,
            rack_id=plan.rack_id,
            planta_id=plan.planta_id,
            tienda_id=plan.tienda.id,
            tecnico=tecnico,
            fecha_original=original,
            fecha_programada=programada,
            fecha_limite=programada + timedelta(days=plan.tolerancia_dias),
        ))
        n += 1

    OrdenPreventiva.objects.bulk_create(nuevas, ignore_conflicts=True)
    return len(nuevas)


def generar_ordenes(dias=HORIZONTE_DIAS_DEFECTO, hoy=None, planes=None):
    """Genera la programación de todos los planes activos hasta hoy + `dias`."""
    hoy = hoy or timezone.localdate()
    hasta = hoy + timedelta(days=dias)
    planes = planes if planes is not None else PlanMantenimiento.objects.filter(activo=True)
    planes = planes.select_related('rack__tienda', 'planta__tienda', 'tecnico')
    total = 0
    for plan in planes:
        with transaction.atomic():
            total += generar_ordenes_plan(plan, hasta, hoy=hoy)
    return total


@transaction.atomic
def replanificar(plan, dias=HORIZONTE_DIAS_DEFECTO, hoy=None):
    """Tras cambiar frecuencia/fecha de inicio/técnico: borra las órdenes
    futuras aún no tocadas y las vuelve a generar."""
    hoy = hoy or timezone.localdate()
    plan.ordenes.filter(
        estado=EstadoOrden.PROGRAMADA,
        fecha_programada__gte=hoy,
        veces_reprogramada=0,
        registro_rack__isnull=True,
        registro_planta__isnull=True,
    ).delete()
    if not plan.activo:
        return 0
    return generar_ordenes_plan(plan, hoy + timedelta(days=dias), hoy=hoy)


# ─────────────────────────────────────────────────────────────────────────────
# Vinculación con la ejecución en campo
# ─────────────────────────────────────────────────────────────────────────────

def _orden_pendiente(filtro_equipo, hoy):
    """La orden abierta más antigua del equipo que ya está en ventana
    (programada como máximo `tolerancia` días en el futuro → se permite adelantar)."""
    candidatas = (
        OrdenPreventiva.objects
        .filter(estado=EstadoOrden.PROGRAMADA, **filtro_equipo)
        .select_related('plan')
        .order_by('fecha_programada')
    )
    for orden in candidatas[:5]:
        if orden.fecha_programada - timedelta(days=orden.plan.tolerancia_dias) <= hoy:
            return orden
        break  # ordenadas por fecha: si la primera no está en ventana, ninguna lo está
    return None


def vincular_inicio_rack(registro):
    """Al iniciar un PREVENTIVO en un rack, marca su orden como en ejecución."""
    if registro.tipo_actividad != TipoActividad.PREVENTIVO:
        return None
    hoy = timezone.localdate(registro.hora_inicio)
    with transaction.atomic():
        orden = _orden_pendiente({'rack': registro.rack}, hoy)
        if not orden:
            return None
        orden.estado = EstadoOrden.EN_EJECUCION
        orden.registro_rack = registro
        orden.iniciada_en = registro.hora_inicio
        if orden.tecnico_id is None:
            orden.tecnico = registro.tecnico
        orden.save()
    return orden


def vincular_cierre_rack(registro):
    """Al cerrar el registro, completa la orden enlazada (o la busca si el
    registro se inició antes de existir la programación)."""
    orden = OrdenPreventiva.objects.filter(registro_rack=registro).first()
    if orden is None:
        orden = vincular_inicio_rack(registro)
    if orden is None:
        return None
    orden.estado = EstadoOrden.COMPLETADA
    orden.completada_en = registro.hora_fin or timezone.now()
    orden.save()
    return orden


def vincular_inicio_planta(registro):
    """Las revisiones de planta siempre son preventivas."""
    hoy = timezone.localdate(registro.hora_inicio) if registro.hora_inicio else timezone.localdate()
    with transaction.atomic():
        orden = _orden_pendiente({'planta': registro.planta}, hoy)
        if not orden:
            return None
        orden.estado = EstadoOrden.EN_EJECUCION
        orden.registro_planta = registro
        orden.iniciada_en = registro.hora_inicio or timezone.now()
        if orden.tecnico_id is None:
            orden.tecnico = registro.tecnico
        orden.save()
    return orden


def vincular_cierre_planta(registro):
    orden = OrdenPreventiva.objects.filter(registro_planta=registro).first()
    if orden is None:
        orden = vincular_inicio_planta(registro)
    if orden is None:
        return None
    orden.estado = EstadoOrden.COMPLETADA
    orden.completada_en = registro.hora_fin or timezone.now()
    orden.save()
    return orden


# ─────────────────────────────────────────────────────────────────────────────
# Acciones del supervisor
# ─────────────────────────────────────────────────────────────────────────────

def _nota(orden, texto, usuario):
    marca = timezone.localtime().strftime('%d/%m/%Y %H:%M')
    autor = (usuario.get_full_name() or usuario.username) if usuario else 'sistema'
    linea = f'[{marca} · {autor}] {texto}'
    orden.notas = f'{orden.notas}\n{linea}'.strip()


def reprogramar(orden, nueva_fecha, motivo, usuario=None):
    if not orden.esta_abierta:
        raise ValueError('Solo se pueden reprogramar órdenes abiertas.')
    if not motivo or not motivo.strip():
        raise ValueError('Indica el motivo de la reprogramación.')
    anterior = orden.fecha_programada
    orden.fecha_programada = nueva_fecha
    orden.veces_reprogramada += 1
    _nota(orden, f'Reprogramada {anterior:%d/%m/%Y} → {nueva_fecha:%d/%m/%Y}: {motivo.strip()}', usuario)
    orden.save()
    return orden


def cancelar(orden, motivo, usuario=None):
    if not orden.esta_abierta:
        raise ValueError('La orden ya está cerrada.')
    if not motivo or not motivo.strip():
        raise ValueError('Indica el motivo de la cancelación.')
    orden.estado = EstadoOrden.CANCELADA
    _nota(orden, f'Cancelada: {motivo.strip()}', usuario)
    orden.save()
    return orden


def asignar_tecnico(orden, tecnico, usuario=None):
    if not orden.esta_abierta:
        raise ValueError('Solo se puede reasignar una orden abierta.')
    orden.tecnico = tecnico
    _nota(orden, f'Asignada a {tecnico}', usuario)
    orden.save()
    return orden


# ─────────────────────────────────────────────────────────────────────────────
# Métricas
# ─────────────────────────────────────────────────────────────────────────────

def metricas(ordenes, hoy=None):
    """KPIs de un conjunto de órdenes (normalmente las de un mes).

    - cumplimiento: completadas / órdenes ya exigibles (fecha_limite < hoy o completadas).
    - puntualidad: completadas a tiempo / completadas.
    """
    hoy = hoy or timezone.localdate()
    ordenes = list(ordenes)
    activas = [o for o in ordenes if o.estado != EstadoOrden.CANCELADA]
    completadas = [o for o in activas if o.estado == EstadoOrden.COMPLETADA]
    vencidas = [o for o in activas if o.esta_vencida(hoy)]
    exigibles = [o for o in activas if o.estado == EstadoOrden.COMPLETADA or o.fecha_limite < hoy]
    a_tiempo = [o for o in completadas if o.a_tiempo]
    return {
        'total': len(activas),
        'completadas': len(completadas),
        'en_ejecucion': sum(1 for o in activas if o.estado == EstadoOrden.EN_EJECUCION),
        'pendientes': sum(1 for o in activas if o.estado in ESTADOS_ABIERTOS and not o.esta_vencida(hoy)),
        'vencidas': len(vencidas),
        'canceladas': len(ordenes) - len(activas),
        'cumplimiento': round(len(completadas) / len(exigibles) * 100, 1) if exigibles else None,
        'puntualidad': round(len(a_tiempo) / len(completadas) * 100, 1) if completadas else None,
    }
