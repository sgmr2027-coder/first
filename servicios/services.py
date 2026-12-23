"""
Lógica de negocio de cambios de aceite y trampas de grasa.

Los tickets, las frecuencias, el cálculo de fechas y las fotos son los mismos de
planning y operations; aquí solo está lo propio de los servicios. Toda acción
deja un EventoServicio: es la línea de tiempo del ticket.
"""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from operations import fotos
from operations.models import MomentoFoto
from planning.models import ESTADOS_ABIERTOS, EstadoOrden, reservar_tickets
from planning.services import (
    HORIZONTE_DIAS_DEFECTO, _MAX_OCURRENCIAS_POR_CORRIDA, _primera_ocurrencia_desde, fecha_ocurrencia,
)

from .models import (
    EventoServicio, ItemServicio, OrdenServicio, PlanServicio, TipoEventoServicio, TipoServicio,
)


def evento(orden, tipo, usuario=None, detalle='', datos=None):
    return EventoServicio.objects.create(
        orden=orden, tipo=tipo, usuario=usuario if getattr(usuario, 'pk', None) else None,
        detalle=detalle[:300], datos=datos or {},
    )


def _nota(orden, texto, usuario):
    marca = timezone.localtime().strftime('%d/%m/%Y %H:%M')
    autor = usuario.nombre_visible if usuario else 'Sistema'
    orden.notas = f'{orden.notas}\n[{marca} · {autor}] {texto}'.strip()


def bloquear(orden_pk):
    """Fila de la orden bloqueada. Sin select_related: PostgreSQL no admite FOR UPDATE con LEFT JOIN."""
    return OrdenServicio.objects.select_for_update().filter(pk=orden_pk).order_by('pk').first()


def _exigir_responsable(empresa, tecnico):
    if bool(empresa) == bool(tecnico):
        raise ValidationError('Asigna el trabajo a una empresa contratista o a un técnico (solo uno).')


def _item(orden, equipo):
    campo = 'rack' if orden.tipo == TipoServicio.ACEITE else 'trampa'
    return ItemServicio(orden=orden, **{campo: equipo})


def _validar_equipos(tipo, tienda, equipos):
    if not equipos:
        raise ValidationError('Elige al menos un equipo.')
    if any(e.tienda_id != tienda.pk or not e.activo for e in equipos):
        raise ValidationError('Hay equipos que no son de esa tienda o están inactivos.')


def crear_orden(*, tipo, tienda, equipos, fecha, usuario, empresa=None, tecnico=None, tolerancia_dias=3,
                plan=None, origen=None, fecha_original=None, detalle=''):
    """Crea una orden (una visita) con sus ítems, ticket y primer evento."""
    _exigir_responsable(empresa, tecnico)
    orden = OrdenServicio.objects.create(
        tipo=tipo, tienda=tienda, plan=plan, origen=origen, empresa=empresa, tecnico=tecnico,
        fecha_original=fecha_original or fecha, fecha_programada=fecha, tolerancia_dias=tolerancia_dias,
        programada_por=usuario,
    )
    ItemServicio.objects.bulk_create([_item(orden, e) for e in equipos])
    evento(orden, TipoEventoServicio.PROGRAMADA, usuario,
           detalle or f'Programado para el {fecha:%d/%m/%Y} · {orden.asignado}',
           {'fecha': fecha.isoformat(), 'ticket': orden.ticket})
    return orden


@transaction.atomic
def programar_una_vez(*, tipo, tienda, equipos, fecha, usuario, empresa=None, tecnico=None, tolerancia_dias=3):
    _validar_equipos(tipo, tienda, equipos)
    return crear_orden(tipo=tipo, tienda=tienda, equipos=equipos, fecha=fecha, usuario=usuario, empresa=empresa,
                       tecnico=tecnico, tolerancia_dias=tolerancia_dias)


# ─────────────────────────────────────────────────────────────────────────────
# Recurrencia
# ─────────────────────────────────────────────────────────────────────────────

def _generar(plan, hoy, dias):
    """Crea las órdenes del plan hasta el horizonte y, pase lo que pase, deja al menos
    la próxima (p. ej. la del año entrante en un plan anual). Idempotente."""
    if not plan.activo:
        return 0
    equipos = plan.equipos_activos()
    if not equipos:
        return 0
    vigentes = plan.ordenes.filter(reemplazada=False)
    ultima = vigentes.order_by('-fecha_original').values_list('fecha_original', flat=True).first()
    desde = hoy if ultima is None else max(hoy, ultima + timedelta(days=1))
    hasta = max(hoy, plan.fecha_inicio) + timedelta(days=dias)
    hay_proxima = vigentes.filter(estado__in=ESTADOS_ABIERTOS, fecha_programada__gte=hoy).exists()
    n = _primera_ocurrencia_desde(plan, desde)
    creadas = 0
    for _ in range(_MAX_OCURRENCIAS_POR_CORRIDA):
        original = fecha_ocurrencia(plan, n, ajustar=False)
        if original > hasta and hay_proxima:
            break
        fecha = fecha_ocurrencia(plan, n)
        crear_orden(tipo=plan.tipo, tienda=plan.tienda, equipos=equipos, fecha=fecha, usuario=plan.creado_por,
                    empresa=plan.empresa, tecnico=plan.tecnico, tolerancia_dias=plan.tolerancia_dias,
                    plan=plan, fecha_original=original)
        creadas += 1
        hay_proxima = True
        n += 1
    return creadas


def asegurar_ordenes(plan_id, hoy=None, dias=HORIZONTE_DIAS_DEFECTO):
    with transaction.atomic():
        # Bloquea solo la fila del plan: dos generaciones a la vez no duplican fechas.
        PlanServicio.objects.select_for_update().filter(pk=plan_id).order_by('pk').first()
        plan = (PlanServicio.objects.select_related('tienda', 'empresa', 'tecnico', 'creado_por')
                .filter(pk=plan_id).first())
        return _generar(plan, hoy or timezone.localdate(), dias) if plan else 0


def generar_ordenes(dias=HORIZONTE_DIAS_DEFECTO, hoy=None):
    return sum(asegurar_ordenes(pk, hoy=hoy, dias=dias)
               for pk in PlanServicio.objects.filter(activo=True).values_list('pk', flat=True))


@transaction.atomic
def crear_plan(*, tipo, tienda, equipos, frecuencia, fecha_inicio, usuario, empresa=None, tecnico=None,
               tolerancia_dias=3):
    _validar_equipos(tipo, tienda, equipos)
    _exigir_responsable(empresa, tecnico)
    plan = PlanServicio.objects.create(
        tipo=tipo, tienda=tienda, frecuencia=frecuencia, fecha_inicio=fecha_inicio, empresa=empresa,
        tecnico=tecnico, tolerancia_dias=tolerancia_dias, creado_por=usuario,
    )
    (plan.racks if tipo == TipoServicio.ACEITE else plan.trampas).set(equipos)
    return plan, asegurar_ordenes(plan.pk)


def _intactas(plan, hoy):
    """Órdenes futuras que nadie ha tocado: se pueden reemplazar o reasignar."""
    return plan.ordenes.filter(estado=EstadoOrden.PROGRAMADA, reemplazada=False, fecha_programada__gte=hoy,
                               veces_reprogramada=0, observaciones='', ejecutado_por='').exclude(
        items__hecho__isnull=False).exclude(fotos__isnull=False)


@transaction.atomic
def replanificar(plan, usuario):
    """Como planning: cancela (sin borrar) las órdenes futuras intactas y las vuelve
    a generar con ticket nuevo. Con el plan en pausa solo cancela."""
    hoy = timezone.localdate()
    for orden in _intactas(plan, hoy):
        orden.estado = EstadoOrden.CANCELADA
        orden.reemplazada = True
        _nota(orden, 'Cancelada por cambio en el plan.', usuario)
        orden.save()
        evento(orden, TipoEventoServicio.CANCELADA, usuario, 'Cancelado: el plan cambió o se pausó.')
    return asegurar_ordenes(plan.pk) if plan.activo else 0


@transaction.atomic
def editar_plan(plan, *, equipos, frecuencia, fecha_inicio, usuario, empresa=None, tecnico=None, tolerancia_dias=3):
    """Cambia el plan. Si solo cambia el responsable, las órdenes futuras se reasignan;
    si cambia el ritmo o los equipos, se reemplazan."""
    _validar_equipos(plan.tipo, plan.tienda, equipos)
    _exigir_responsable(empresa, tecnico)
    rel = plan.racks if plan.tipo == TipoServicio.ACEITE else plan.trampas
    cambia_ritmo = (
        (plan.frecuencia, plan.fecha_inicio, plan.tolerancia_dias) != (frecuencia, fecha_inicio, tolerancia_dias)
        or set(rel.values_list('pk', flat=True)) != {e.pk for e in equipos}
    )
    cambia_responsable = (plan.empresa, plan.tecnico) != (empresa, tecnico)
    plan.frecuencia, plan.fecha_inicio, plan.tolerancia_dias = frecuencia, fecha_inicio, tolerancia_dias
    plan.empresa, plan.tecnico = empresa, tecnico
    plan.save()
    rel.set(equipos)
    if cambia_ritmo:
        replanificar(plan, usuario)
    elif cambia_responsable:
        for orden in _intactas(plan, timezone.localdate()):
            reasignar(orden, usuario, empresa=empresa, tecnico=tecnico, motivo='Cambio de responsable del plan')
    return plan


@transaction.atomic
def pausar_plan(plan, activo, usuario):
    plan.activo = activo
    plan.save(update_fields=['activo'])
    return replanificar(plan, usuario) if not activo else asegurar_ordenes(plan.pk)


# ─────────────────────────────────────────────────────────────────────────────
# Acciones del programador
# ─────────────────────────────────────────────────────────────────────────────

def _abierta(orden_pk, estados=ESTADOS_ABIERTOS, mensaje='La orden ya está cerrada.'):
    orden = bloquear(orden_pk)
    if orden is None or orden.estado not in estados:
        raise ValidationError(mensaje)
    return orden


def _motivo(texto):
    texto = (texto or '').strip()
    if not texto:
        raise ValidationError('Indica el motivo.')
    return texto


@transaction.atomic
def reprogramar(orden, fecha, motivo, usuario):
    orden = _abierta(orden.pk, (EstadoOrden.PROGRAMADA,), 'Solo se reprograma una orden sin iniciar.')
    motivo = _motivo(motivo)
    anterior = orden.fecha_programada
    orden.fecha_programada = fecha
    orden.veces_reprogramada += 1
    _nota(orden, f'Reprogramada {anterior:%d/%m/%Y} → {fecha:%d/%m/%Y}: {motivo}', usuario)
    orden.save()
    evento(orden, TipoEventoServicio.REPROGRAMADA, usuario, f'{anterior:%d/%m/%Y} → {fecha:%d/%m/%Y} · {motivo}',
           {'fecha': [anterior.isoformat(), fecha.isoformat()]})
    return orden


@transaction.atomic
def reasignar(orden, usuario, *, empresa=None, tecnico=None, motivo=''):
    """Mismo tipo de responsable → conserva el ticket. Contratista ↔ técnico → ticket
    nuevo (MP-C / MP-T) y el anterior queda en la línea de tiempo."""
    _exigir_responsable(empresa, tecnico)
    orden = _abierta(orden.pk, (EstadoOrden.PROGRAMADA,),
                     'Solo se reasigna una orden sin iniciar. Si está en ejecución, libérala primero.')
    if (orden.empresa_id, orden.tecnico_id) == (getattr(empresa, 'pk', None), getattr(tecnico, 'pk', None)):
        return orden
    anterior, ticket, prefijo = orden.asignado, orden.ticket, orden.prefijo_ticket
    orden.empresa, orden.tecnico = empresa, tecnico
    orden.ejecutado_por = ''  # el nuevo responsable escribe el nombre de su gente
    if orden.prefijo_ticket != prefijo:
        orden.ticket = reservar_tickets(1, orden.prefijo_ticket)[0]
    texto = f'{anterior} → {orden.asignado}'
    if orden.ticket != ticket:
        texto += f' · ticket {ticket} → {orden.ticket}'
    if motivo.strip():
        texto += f' · {motivo.strip()}'
    _nota(orden, f'Reasignada: {texto}', usuario)
    orden.save()
    evento(orden, TipoEventoServicio.REASIGNADA, usuario, texto, {'ticket': [ticket, orden.ticket]})
    return orden


@transaction.atomic
def cancelar(orden, motivo, usuario):
    orden = _abierta(orden.pk)
    motivo = _motivo(motivo)
    orden.estado = EstadoOrden.CANCELADA
    _nota(orden, f'Cancelada: {motivo}', usuario)
    orden.save()
    evento(orden, TipoEventoServicio.CANCELADA, usuario, motivo)
    if orden.plan_id:
        asegurar_ordenes(orden.plan_id)
    return orden


@transaction.atomic
def liberar(orden, usuario):
    """Devuelve a programada una orden en ejecución. Lo escrito y las fotos se conservan."""
    orden = _abierta(orden.pk, (EstadoOrden.EN_EJECUCION,), 'Solo se libera una orden en ejecución.')
    orden.estado = EstadoOrden.PROGRAMADA
    orden.iniciada_en = None
    _nota(orden, 'Liberada: vuelve a programada.', usuario)
    orden.save()
    evento(orden, TipoEventoServicio.LIBERADA, usuario, 'Devuelta a programada; se conserva lo escrito.')
    return orden


# ─────────────────────────────────────────────────────────────────────────────
# Ejecución
# ─────────────────────────────────────────────────────────────────────────────

@transaction.atomic
def iniciar(orden, usuario):
    orden = bloquear(orden.pk)
    if orden.externa:
        raise ValidationError(f'{orden.empresa.nombre} reporta en su propia aplicación: no se inicia en SIGMA.')
    if orden.estado == EstadoOrden.EN_EJECUCION:
        return orden  # otra persona de la misma empresa ya la inició: se continúa
    if not orden.puede_iniciarse:
        raise ValidationError('Esta orden todavía no se puede iniciar.'
                              if orden.estado == EstadoOrden.PROGRAMADA else 'La orden ya está cerrada.')
    orden.estado = EstadoOrden.EN_EJECUCION
    orden.iniciada_en = timezone.now()
    orden.save()
    evento(orden, TipoEventoServicio.INICIADA, usuario, f'Iniciado por {usuario.nombre_visible}')
    return orden


def cerrar(orden, items, usuario, detalle=''):
    """Cierra una orden ya diligenciada y validada (dentro de la transacción del
    informe, con la fila bloqueada). `items` ya traen `hecho` y `motivo`."""
    ahora = timezone.now()
    hechos = [i for i in items if i.hecho]
    if not hechos:
        motivos = '; '.join(f'{i.equipo.id_qr}: {i.motivo}' for i in items)
        orden.estado = EstadoOrden.PROGRAMADA
        orden.iniciada_en = None
        _nota(orden, f'No se pudo realizar. {motivos}', usuario)
        orden.save()
        evento(orden, TipoEventoServicio.NO_REALIZADA, usuario, motivos)
        return None
    orden.estado = EstadoOrden.COMPLETADA
    orden.completada_en = ahora
    orden.ejecutado_usuario = usuario
    orden.save()
    evento(orden, TipoEventoServicio.COMPLETADA, usuario,
           ' · '.join(filter(None, [f'Completado: {len(hechos)} de {len(items)} equipos.', detalle])))
    nueva = None
    pendientes = [i for i in items if not i.hecho]
    if pendientes:
        fecha = timezone.localdate() + timedelta(days=orden.tolerancia_dias)
        nueva = crear_orden(
            tipo=orden.tipo, tienda=orden.tienda, equipos=[i.equipo for i in pendientes], fecha=fecha,
            usuario=usuario, empresa=orden.empresa, tecnico=orden.tecnico,
            tolerancia_dias=orden.tolerancia_dias, origen=orden,
            detalle=f'Pendiente de {orden.ticket} para el {fecha:%d/%m/%Y}',
        )
        evento(orden, TipoEventoServicio.PROGRAMADA, usuario,
               f'Lo pendiente quedó en {nueva.ticket}.', {'ticket': nueva.ticket})
    if orden.plan_id:
        asegurar_ordenes(orden.plan_id)
    return nueva


@transaction.atomic
def marcar_hecho(orden, *, usuario, fecha_realizada, numero_reporte='', nota='', no_hechos=None, soportes=()):
    """Cierra el trabajo de un contratista que reporta en su propia aplicación: sin
    checklist ni fotos obligatorias. `no_hechos` = {pk del ítem: motivo}. Lo que ya
    se hubiera escrito en el informe se conserva."""
    orden = _abierta(orden.pk)
    if not orden.externa:
        raise ValidationError('Solo se marca como hecho el trabajo de un contratista que no reporta en SIGMA.')
    if fecha_realizada > timezone.localdate():
        raise ValidationError('La fecha de realización no puede ser futura.')
    no_hechos = no_hechos or {}
    items = list(orden.items.select_related('rack', 'trampa').order_by('pk'))
    for item in items:
        item.hecho = item.pk not in no_hechos
        item.motivo = '' if item.hecho else (no_hechos[item.pk] or '').strip()[:300]
        if not item.hecho and not item.motivo:
            raise ValidationError(f'Escribe por qué no se hizo {item.equipo.id_qr}.')
        item.save(update_fields=['hecho', 'motivo'])
    for archivo in soportes:
        fotos.agregar_foto(orden, MomentoFoto.ORDEN, archivo, constancia=True)
    if any(i.hecho for i in items):
        orden.fecha_realizada = fecha_realizada
        orden.numero_reporte = numero_reporte.strip()
    if nota.strip():
        _nota(orden, nota.strip(), usuario)
    detalle = f'Marcado como hecho por {usuario.nombre_visible} · realizado el {fecha_realizada:%d/%m/%Y}'
    if numero_reporte.strip():
        detalle += f' · reporte {numero_reporte.strip()}'
    return cerrar(orden, items, usuario, detalle=detalle)
