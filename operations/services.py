"""
Lógica del cronómetro y validaciones de negocio.
"""
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.db.models import Q

from inventory.models import SIN_AIRES, AireAcondicionado, Tienda
from planning import services as programacion
from verificaciones import services as verificaciones

from .models import RegistroActividad, RevisionAire, TipoActividad, VisitaAires


def tecnico_tiene_tarea_abierta(tecnico):
    """True si el técnico tiene un registro sin cerrar (sin hora_fin)."""
    return RegistroActividad.objects.filter(
        tecnico=tecnico,
        hora_fin__isnull=True,
        cerrado=False
    ).exists()


def obtener_tarea_abierta(tecnico):
    """Devuelve el RegistroActividad abierto del técnico o None."""
    return RegistroActividad.objects.filter(
        tecnico=tecnico,
        hora_fin__isnull=True,
        cerrado=False
    ).first()


def iniciar_actividad(tecnico, rack, tipo_actividad):
    """
    Crea el registro y arranca el cronómetro en el servidor.
    Lanza ValueError si el técnico ya tiene una tarea abierta.
    """
    if tecnico_tiene_tarea_abierta(tecnico):
        raise ValueError('Tienes abierta una actividad en otro equipo, ciérrala para avanzar con otro.')
    if tipo_actividad not in [c[0] for c in TipoActividad.choices]:
        raise ValueError('Tipo de actividad no válido.')
    return RegistroActividad.objects.create(
        rack=rack,
        tecnico=tecnico,
        tipo_actividad=tipo_actividad,
        hora_inicio=timezone.now(),
    )


def duracion_minutos(hora_inicio, hora_fin):
    """Calcula duración en minutos. None si falta hora_fin."""
    if not hora_fin:
        return None
    delta = hora_fin - hora_inicio
    return round(delta.total_seconds() / 60, 1)


def es_duracion_sospechosa(minutos, umbral_minutos=5):
    """Alertar si el tiempo es sospechosamente corto (ej. &lt; 5 min)."""
    if minutos is None:
        return False
    return minutos < umbral_minutos


# ─────────────────────────────────────────────────────────────────────────────
# Visitas de aires acondicionados
# ─────────────────────────────────────────────────────────────────────────────

def visita_abierta(tecnico):
    """La visita de aires sin finalizar del técnico, o None."""
    return VisitaAires.objects.filter(tecnico=tecnico, cerrado=False).select_related('tienda').first()


def aires_de_tienda(tienda):
    return AireAcondicionado.objects.filter(tienda=tienda, activo=True).order_by('ubicacion', 'id_qr')


def iniciar_visita_aires(tecnico, tienda):
    """Abre la visita con los aires activos de la tienda (o devuelve la que el mismo
    técnico ya tiene allí). Lanza ValueError si no se puede."""
    if not tienda.aires_activo:
        raise ValueError(SIN_AIRES)
    try:
        with transaction.atomic():
            # Bloquea la tienda: dos inicios a la vez se atienden uno detrás del otro.
            Tienda.objects.select_for_update().filter(pk=tienda.pk).order_by('pk').first()
            mia = visita_abierta(tecnico)
            if mia:
                if mia.tienda_id == tienda.pk:
                    return mia
                raise ValueError(f'Tienes abierta la visita de aires de {mia.tienda.nombre}; '
                                 'finalízala antes de iniciar otra.')
            otra = VisitaAires.objects.filter(tienda=tienda, cerrado=False).select_related('tecnico').first()
            if otra:
                raise ValueError(f'{otra.tecnico.nombre_visible} ya tiene abierta una visita de aires en esta tienda.')
            aires = programacion.estados_aires(list(aires_de_tienda(tienda)))
            incluidos = [a for a in aires if a.permitido]
            if not incluidos:
                raise ValueError('No hay aires con preventivo programado para hoy en esta tienda. '
                                 'Pide al coordinador que los programe.' if aires
                                 else 'Esta tienda no tiene aires activos.')
            pendientes = verificaciones.pendientes_obligatorias(incluidos)
            if pendientes:
                raise verificaciones.VerificacionPendiente(verificaciones.mensaje_pendiente(pendientes))
            visita = VisitaAires.objects.create(tienda=tienda, tecnico=tecnico, hora_inicio=timezone.now())
            RevisionAire.objects.bulk_create(
                [RevisionAire(visita=visita, aire=a, orden=a.orden) for a in incluidos])
            programacion.vincular_inicio_aires(visita, [a.orden for a in incluidos if a.orden])
            return visita
    except IntegrityError:  # la base de datos impidió una segunda visita abierta
        raise ValueError('Ya hay una visita de aires abierta. Actualiza la página.')


def cerrar_visita_abandonada(visita_id, usuario):
    """Un programador cierra la visita que un técnico dejó abierta, para liberar la
    tienda. Lo ya revisado cuenta; lo demás queda sin revisar y su preventivo vuelve
    a programado. Devuelve la visita, o None si ya estaba cerrada."""
    with transaction.atomic():
        visita = VisitaAires.objects.select_for_update().filter(pk=visita_id, cerrado=False).order_by('pk').first()
        if visita is None:
            return None
        revisiones = list(visita.revisiones.select_related('aire'))
        for revision in revisiones:
            con_datos = any(k != 'observacion' for k in revision.datos)
            if (revision.revisado and con_datos) or (revision.revisado is False and revision.motivo):
                continue
            revision.revisado = False
            revision.motivo = revision.motivo or f'Visita cerrada por {usuario.nombre_visible} sin revisar este aire'[:200]
            revision.save(update_fields=['revisado', 'motivo'])
        nota = f'Visita cerrada por {usuario.nombre_visible}; el técnico la dejó abierta.'
        visita.observaciones = f'{visita.observaciones}\n{nota}'.strip()
        visita.hora_fin = timezone.now()
        visita.cerrado = True
        visita.save(update_fields=['observaciones', 'hora_fin', 'cerrado'])
        programacion.vincular_cierre_aires(visita, revisiones)
    return visita
