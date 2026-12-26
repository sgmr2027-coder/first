"""Reglas de la verificación del inventario: quién la puede hacer, cuándo se exige y su envío.

No importa nada de `operations`: los inicios de preventivo lo importan a él.
"""
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from inventory import normalizacion as norm
from inventory.forms import buscar_por_qr

from . import datos as datos_equipo
from .forms import formulario_de
from .models import (
    Estado, MomentoVerificacion, Resultado, TandaTienda, Tipo, Verificacion,
)

PREFIJOS = {Tipo.RACK: 'RACK', Tipo.UNIDAD: 'UND', Tipo.PLANTA: 'PL', Tipo.AIRE: 'AIRE', Tipo.TRAMPA: 'TG',
            Tipo.NEVERA: 'NEV', Tipo.CAMARA: 'CAM'}
FALTA_DATO = ('Para confirmar que está correcto deben estar la marca, el modelo y el serial. '
              'Elige «Está y hay que corregir datos» y complétalos.')


class VerificacionPendiente(ValueError):
    """No se puede iniciar el preventivo sin haber enviado antes la verificación."""


class NoDisponible(ValueError):
    """Otra persona la tiene, o ya se envió."""


# ── Obligatoriedad ──────────────────────────────────────────────────────────

def pendientes_obligatorias(equipos, hoy=None):
    """Los de `equipos` que hay que verificar antes de su preventivo: la tanda de su tienda ya
    empezó y nunca se ha enviado una verificación suya. Dos consultas."""
    hoy = hoy or timezone.localdate()
    iniciadas = set(TandaTienda.objects
                    .filter(tienda_id__in={e.tienda_id for e in equipos}, tanda__inicio__lte=hoy)
                    .values_list('tienda_id', flat=True))
    candidatos = [e for e in equipos if e.tienda_id in iniciadas]
    if not candidatos:
        return []
    enviadas = set(Verificacion.objects
                   .filter(equipo_id__in=[e.pk for e in candidatos], enviada_en__isnull=False)
                   .values_list('tipo', 'equipo_id'))
    return [e for e in candidatos if (datos_equipo.tipo_de_equipo(e), e.pk) not in enviadas]


def pendiente_obligatoria(equipo, hoy=None):
    return bool(pendientes_obligatorias([equipo], hoy))


def url_verificar(equipo):
    return reverse('verificaciones:equipo', args=[datos_equipo.tipo_de_equipo(equipo), equipo.pk])


def estado_ficha(equipo):
    """Lo que muestra la ficha de un equipo sobre su verificación."""
    return {'url': url_verificar(equipo), 'pendiente': pendiente_obligatoria(equipo)}


def mensaje_pendiente(equipos):
    codigos = ', '.join(e.id_qr for e in equipos)
    return f'Antes de iniciar el preventivo, envía la verificación de datos de: {codigos}.'


# ── Creación ────────────────────────────────────────────────────────────────

def abierta_de(tipo, equipo_id):
    return (Verificacion.objects.filter(tipo=tipo, equipo_id=equipo_id).exclude(estado=Estado.APROBADA)
            .select_related('tecnico').first())


def _propia(verificacion, tecnico):
    if verificacion.tecnico_id == tecnico.pk:
        return verificacion
    nombre = verificacion.tecnico.nombre_visible
    if verificacion.estado == Estado.ENVIADA:
        raise NoDisponible(f'{nombre} ya envió la verificación de este equipo; está por aprobar.')
    raise NoDisponible(f'{nombre} tiene en proceso la verificación de este equipo.')


def iniciar(tecnico, equipo):
    """La verificación abierta de ese equipo (si es de `tecnico`) o una nueva en borrador."""
    tipo = datos_equipo.tipo_de_equipo(equipo)
    existente = abierta_de(tipo, equipo.pk)
    if existente:
        return _propia(existente, tecnico)
    try:
        with transaction.atomic():
            return Verificacion.objects.create(
                tienda=equipo.tienda, tipo=tipo, equipo_id=equipo.pk, codigo=equipo.id_qr, tecnico=tecnico,
                datos_antes=datos_equipo.leer(equipo))
    except IntegrityError:  # otro toque u otro técnico la creó al tiempo
        existente = abierta_de(tipo, equipo.pk)
        if existente is None:
            raise
        return _propia(existente, tecnico)


def sugerir_codigo(tienda, tipo):
    """NEV-1544-01: el primero libre en el inventario y en las propuestas abiertas."""
    base = norm.texto(f'{PREFIJOS[tipo]}-{tienda.codigo or tienda.pk}')
    propuestos = {norm.clave(c) for c in Verificacion.objects.filter(equipo_id__isnull=True)
                  .exclude(estado=Estado.APROBADA).values_list('codigo', flat=True)}
    n = 1
    while True:
        codigo = f'{base}-{n:02d}'
        if norm.clave(codigo) not in propuestos and not buscar_por_qr(codigo):
            return codigo
        n += 1


def tipos_nuevos(tienda):
    """Los tipos que se pueden proponer en la tienda (aires solo donde su zona los trabaja)."""
    return [t for t in Tipo if t != Tipo.AIRE or tienda.aires_activo]


def proponer_nuevo(tecnico, tienda, tipo):
    """«Falta este equipo». Si ya tiene una propuesta vacía igual, la retoma (doble toque)."""
    if tipo not in tipos_nuevos(tienda):
        raise NoDisponible('Ese tipo de equipo no se puede agregar en esta tienda.')
    vacia = Verificacion.objects.filter(
        tienda=tienda, tipo=tipo, equipo_id__isnull=True, tecnico=tecnico, estado=Estado.BORRADOR,
        datos_tecnico={}, fotos__isnull=True).first()
    if vacia:
        return vacia
    for _ in range(5):
        try:
            with transaction.atomic():
                return Verificacion.objects.create(
                    tienda=tienda, tipo=tipo, codigo=sugerir_codigo(tienda, tipo), tecnico=tecnico,
                    resultado=Resultado.NUEVO)
        except IntegrityError:  # otro tomó ese código al tiempo: se busca el siguiente
            continue
    raise NoDisponible('No se pudo crear. Vuelve a intentar.')


# ── Guardar, enviar y descartar ─────────────────────────────────────────────

def _bloquear(pk, tecnico):
    """La verificación del técnico, bloqueada. Sin select_related (PostgreSQL)."""
    verificacion = Verificacion.objects.select_for_update().filter(pk=pk, tecnico=tecnico).order_by('pk').first()
    if verificacion is None or not verificacion.editable:
        raise NoDisponible('Esta verificación ya se envió; no se puede cambiar.')
    return verificacion


def fotos_faltantes(verificacion):
    """Etiquetas de las fotos obligatorias que aún no están."""
    if verificacion.resultado == Resultado.NO_ESTA:
        return []
    pedidas = [MomentoVerificacion.EQUIPO]
    if not verificacion.sin_placa and verificacion.tipo != Tipo.TRAMPA:
        pedidas.insert(0, MomentoVerificacion.PLACA)
    cargadas = set(verificacion.fotos.values_list('momento', flat=True))
    return [m.label for m in pedidas if m not in cargadas]


@transaction.atomic
def guardar(pk, tecnico, post, enviar=False):
    """Guarda lo escrito y, con `enviar`, la envía si está completa. Devuelve
    (verificacion, formulario con errores o None, lista de errores). Del POST no se toma
    ni el código ni la tienda."""
    v = _bloquear(pk, tecnico)
    equipo = None
    if v.equipo_id:
        equipo = datos_equipo.equipos_de_tipo(v.tipo).filter(pk=v.equipo_id).select_related('tienda').first()
        if equipo is None:
            raise NoDisponible('Este equipo ya no está activo en el inventario.')
        v.tienda, v.codigo = equipo.tienda, equipo.id_qr
        resultado = post.get('resultado', '')
        v.resultado = resultado if resultado in (Resultado.CORRECTO, Resultado.CORREGIR, Resultado.NO_ESTA) else ''
        v.datos_antes = datos_equipo.leer(equipo)
    v.sin_placa = v.tipo != Tipo.TRAMPA and bool(post.get('sin_placa'))
    v.observacion = post.get('observacion', '').strip()[:2000]

    errores, form = [], None
    if v.resultado in (Resultado.CORREGIR, Resultado.NUEVO):
        form = formulario_de(v.tipo)(post, tienda=v.tienda, sin_placa=v.sin_placa, estricto=enviar)
        valido = form.is_valid()
        v.datos_tecnico = form.datos()
        if not valido:
            errores.append('Revisa los campos marcados.')
    else:
        v.datos_tecnico = v.datos_antes if v.resultado == Resultado.CORRECTO else {}

    if enviar:
        if not v.resultado:
            errores.append('Elige qué pasa con el equipo.')
        if (v.resultado == Resultado.CORRECTO and v.tipo != Tipo.TRAMPA and not v.sin_placa
                and not all(v.datos_antes.get(c) for c in ('marca', 'modelo', 'serie'))):
            errores.append(FALTA_DATO)
        faltan = fotos_faltantes(v)
        if v.resultado and faltan:
            errores.append(f'Falta: {", ".join(faltan).lower()}.')
        if not errores:
            v.estado = Estado.ENVIADA
            v.enviada_en = timezone.now()
    v.save()
    return v, form, errores


@transaction.atomic
def descartar(pk, tecnico):
    """Borra un borrador que nunca se envió (p. ej. un «Falta este equipo» por error)."""
    v = _bloquear(pk, tecnico)
    if v.estado != Estado.BORRADOR or v.enviada_en:
        raise NoDisponible('Ya se envió una vez; no se puede descartar.')
    conectadas = Verificacion.objects.filter(tienda_id=v.tienda_id, datos_tecnico__rack_propuesto=v.pk)
    if v.tipo in (Tipo.RACK, Tipo.UNIDAD) and not v.equipo_id and conectadas.exists():
        raise NoDisponible('Hay equipos conectados a esta propuesta; cambia primero su conexión.')
    v.delete()

