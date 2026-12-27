"""Reglas de la verificación del inventario: quién la puede hacer, cuándo se exige, su envío,
su aprobación y cuánto dura.

De `operations` solo usa modelos: los inicios de preventivo importan este módulo.
"""
import calendar
import hashlib
import json
from datetime import date, timedelta
from typing import NamedTuple

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from inventory import normalizacion as norm
from inventory.forms import _describir, _duplicado, buscar_por_qr, leer_compresores
from inventory.models import Marca, RegistroPlanta, Tienda, TipoEquipoMarca
from operations.models import RegistroActividad, VisitaAires
from planning import services as programacion
from planning.models import EstadoOrden, TipoEvento
from servicios.models import OrdenServicio
from users.zonas import zona_visible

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


class NoAprobado(ValueError):
    """La aprobación no se hizo (y nada cambió). `cambio` = el equipo ya no está como se envió."""

    def __init__(self, errores, form=None, enlace=None, cambio=False):
        super().__init__(' '.join(errores))
        self.errores, self.form, self.enlace, self.cambio = errores, form, enlace, cambio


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
    clave = (datos_equipo.tipo_de_equipo(equipo), equipo.pk)
    return {'url': url_verificar(equipo), 'pendiente': pendiente_obligatoria(equipo),
            'aviso': situaciones([equipo])[clave].aviso}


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
    continuar = ' Puedes usar «Continuar yo».' if verificacion.tomable else ''
    raise NoDisponible(f'{nombre} tiene en proceso la verificación de este equipo.{continuar}')


@transaction.atomic
def tomar(pk, tecnico):
    """«Continuar yo»: un borrador nunca enviado pasa a otro técnico con sus datos y fotos."""
    v = Verificacion.objects.select_for_update().filter(pk=pk).order_by('pk').first()
    if v is None:
        raise NoDisponible('Ese borrador ya no existe.')
    if v.tecnico_id != tecnico.pk:
        if not v.tomable:
            raise NoDisponible('Ya se envió; la termina quien la hizo.')
        v.tecnico = tecnico
        v.save(update_fields=['tecnico'])
    return v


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
    """«Agregar un equipo nuevo». Si ya tiene una propuesta vacía igual, la retoma (doble toque)."""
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
    """Borra un borrador que nunca se envió (p. ej. un «Agregar un equipo nuevo» por error)."""
    v = _bloquear(pk, tecnico)
    if v.estado != Estado.BORRADOR or v.enviada_en:
        raise NoDisponible('Ya se envió una vez; no se puede descartar.')
    conectadas = Verificacion.objects.filter(tienda_id=v.tienda_id, datos_tecnico__rack_propuesto=v.pk)
    if v.tipo in (Tipo.RACK, Tipo.UNIDAD) and not v.equipo_id and conectadas.exists():
        raise NoDisponible('Hay equipos conectados a esta propuesta; cambia primero su conexión.')
    v.delete()



# ── Aprobación ──────────────────────────────────────────────────────────────

# Para qué se usa la marca de cada tipo. Las trampas no tienen.
USO_MARCA = {Tipo.RACK: TipoEquipoMarca.RACK, Tipo.UNIDAD: TipoEquipoMarca.RACK,
             Tipo.PLANTA: TipoEquipoMarca.PLANTA, Tipo.AIRE: TipoEquipoMarca.AIRE,
             Tipo.NEVERA: TipoEquipoMarca.FRIO, Tipo.CAMARA: TipoEquipoMarca.FRIO}
POR_REVISAR = (Estado.ENVIADA, Estado.DEVUELTA)


def huella(equipo):
    """Identifica cómo está el equipo ahora, para confirmar que se vio antes de sobrescribirlo."""
    actual = [equipo.tienda_id, datos_equipo.leer(equipo)]
    return hashlib.sha256(json.dumps(actual, sort_keys=True).encode()).hexdigest()[:20]


def cambio_desde_el_envio(verificacion, equipo):
    return (equipo.tienda_id != verificacion.tienda_id
            or datos_equipo.leer(equipo) != verificacion.datos_antes)


def _visible(usuario, tienda_id):
    zona = Tienda.objects.filter(pk=tienda_id).values_list('zona_id', flat=True).first()
    return zona_visible(usuario, zona)


def _por_revisar(pk, usuario, estados):
    """La verificación bloqueada, si es de una zona que ve y está en uno de `estados`."""
    v = Verificacion.objects.select_for_update().filter(pk=pk).order_by('pk').first()
    if v is None or not _visible(usuario, v.tienda_id):
        raise NoDisponible('Esa verificación no está disponible.')
    if v.estado not in estados:
        raise NoDisponible({Estado.APROBADA: 'Ya se aprobó.', Estado.DEVUELTA: 'Ya se devolvió.',
                            Estado.BORRADOR: 'Todavía no se ha enviado.'}.get(v.estado, 'Ya no se puede cambiar.'))
    return v


@transaction.atomic
def devolver(pk, usuario, motivo):
    v = _por_revisar(pk, usuario, (Estado.ENVIADA,))
    motivo = (motivo or '').strip()[:500]
    if not motivo:
        raise NoAprobado(['Escribe qué debe corregir el técnico.'])
    v.estado, v.motivo = Estado.DEVUELTA, motivo
    v.revisada_por, v.revisada_en = usuario, timezone.now()
    v.save(update_fields=['estado', 'motivo', 'revisada_por', 'revisada_en'])
    return v


def _ampliar(marca, uso):
    """Deja la marca disponible para `uso` sin quitarle ninguno de los que ya tenía."""
    tipo = marca.tipo_equipo
    if uso == TipoEquipoMarca.AIRE:
        marca.para_aires = True
        return
    if tipo == TipoEquipoMarca.AIRE:
        marca.para_aires, marca.tipo_equipo = True, uso
    elif uso == TipoEquipoMarca.RACK:
        marca.tipo_equipo = TipoEquipoMarca.AMBOS if tipo == TipoEquipoMarca.PLANTA else TipoEquipoMarca.RACK
    else:  # plantas o frío sobre una de refrigeración, plantas o frío
        marca.tipo_equipo = TipoEquipoMarca.AMBOS


def asegurar_marca(nombre, uso, usuario):
    """El nombre tal como queda en el catálogo; la crea o la amplía si hace falta."""
    clave = norm.clave(nombre)
    marca = next((m for m in Marca.objects.all() if norm.clave(m.nombre) == clave), None)
    if marca is None:
        return Marca.objects.create(nombre=nombre, tipo_equipo=uso, creada_por=usuario).nombre
    if not marca.activo:
        raise ValidationError(f'La marca {marca.nombre} está desactivada. Actívala en Marcas o elige otra.')
    if not Marca.para(uso).filter(pk=marca.pk).exists():
        _ampliar(marca, uso)
        marca.save()
    return marca.nombre


def _duplicados(usuario, tipo, equipo, valores):
    """Seriales (y equipos sin serial) que ya están en el inventario. En un equipo que ya existe
    solo se revisa lo que cambia, para no frenarlo por datos viejos."""
    errores = []
    modelo_cls = datos_equipo.MODELOS[tipo]
    marca, serie = valores.get('marca'), valores.get('serie')
    nuevo = equipo.pk is None
    if marca and serie and (nuevo or (norm.clave(marca), norm.clave(serie))
                            != (norm.clave(equipo.marca), equipo.clave_serie)):
        otro = (modelo_cls.objects.filter(marca=marca, clave_serie=norm.clave(serie)).exclude(pk=equipo.pk)
                .select_related('tienda').first())
        if otro:
            errores.append(_duplicado(usuario, otro, 'Ese serial',
                                      f'Ya existe un equipo {marca} con el serial {otro.serie}: {_describir(otro)}.'))
    if nuevo and marca and valores.get('modelo') and not serie:
        ubicacion = norm.clave(valores.get('ubicacion'))
        for otro in modelo_cls.objects.filter(tienda=equipo.tienda, marca=marca, modelo=valores['modelo']):
            if norm.clave(otro.ubicacion) == ubicacion:
                errores.append(f'Parece un equipo ya registrado ({_describir(otro)}, mismo modelo y ubicación). '
                               'Si es otro, escribe su serial o una ubicación distinta.')
                break
    if tipo in (Tipo.RACK, Tipo.UNIDAD):
        if tipo == Tipo.RACK:
            seriales = [f.get('serie', '') for f in valores.get('compresores', [])]
        else:
            seriales = [valores.get('compresor_serie', '')]
        propios = set() if nuevo else {c.clave_serie for c in equipo.detalles_compresores.all()}
        data = {f'comp-{n}-serie': s for n, s in enumerate(seriales, 1) if norm.clave(s) not in propios}
        errores += leer_compresores(data, len(seriales), 0, usuario)[1]
    return errores


def _trabajo_abierto(tipo, equipo):
    """Por qué no se puede dejar inactivo un equipo que «no está»."""
    errores = []
    en_curso = {'estado': EstadoOrden.EN_EJECUCION}
    if tipo in (Tipo.RACK, Tipo.UNIDAD):
        if RegistroActividad.objects.filter(rack=equipo, cerrado=False).exists():
            errores.append('Tiene una intervención sin cerrar.')
        if OrdenServicio.objects.filter(items__rack=equipo, **en_curso).exists():
            errores.append('Tiene una orden de servicio en curso.')
        if equipo.neveras.filter(activo=True).exists() or equipo.camarafrigorificas.filter(activo=True).exists():
            errores.append('Tiene neveras o cámaras conectadas: cambia primero su conexión.')
    elif tipo == Tipo.PLANTA:
        if RegistroPlanta.objects.filter(planta=equipo, cerrado=False).exists():
            errores.append('Tiene una revisión sin cerrar.')
    elif tipo == Tipo.AIRE:
        if VisitaAires.objects.filter(cerrado=False, revisiones__aire=equipo).exists():
            errores.append('Está en una visita de aires sin cerrar.')
    elif tipo == Tipo.TRAMPA:
        if OrdenServicio.objects.filter(items__trampa=equipo, **en_curso).exists():
            errores.append('Tiene una orden de servicio en curso.')
    return errores


def _dar_de_baja(tipo, equipo, usuario):
    """Deja inactivo el equipo que «no está»: pausa sus planes y cancela sus preventivos sin iniciar.
    Su historial se conserva."""
    equipo.activo = False
    equipo.save(update_fields=['activo'])
    if tipo not in (Tipo.RACK, Tipo.UNIDAD, Tipo.PLANTA, Tipo.AIRE):
        return
    motivo = 'El equipo no está en la tienda, según la verificación del inventario.'
    for plan in equipo.planes.filter(activo=True):
        plan.activo = False
        plan.save(update_fields=['activo'])
        programacion.registrar_evento(TipoEvento.PLAN_MODIFICADO, usuario, plan=plan, detalle=f'Plan pausado. {motivo}')
    for orden in equipo.ordenes_preventivas.filter(estado=EstadoOrden.PROGRAMADA):
        programacion.cancelar(orden, motivo, usuario)


def _codigo_nuevo(v, usuario, post):
    codigo = norm.texto(post.get('codigo', v.codigo))
    if not norm.clave(codigo) or len(codigo) > 100:
        return codigo, ['Escribe el código del equipo (máximo 100 caracteres).']
    existente = buscar_por_qr(codigo)
    if existente:
        return codigo, [_duplicado(usuario, existente, 'Ese código',
                                   f'Ese código ya está registrado: {_describir(existente)}.')]
    otras = (Verificacion.objects.filter(equipo_id__isnull=True).exclude(estado=Estado.APROBADA)
             .exclude(pk=v.pk).values_list('codigo', flat=True))
    if norm.clave(codigo) in {norm.clave(c) for c in otras}:
        return codigo, ['Otro equipo propuesto ya tiene ese código.']
    return codigo, []


def _formulario_aprobado(v, tienda, post, actual, cambio):
    """(formulario, datos a escribir). Los datos son None si se confirmó «correcto» sin tocar nada."""
    clase = formulario_de(v.tipo)
    if v.resultado == Resultado.CORRECTO:
        form = clase(post, tienda=tienda, sin_placa=v.sin_placa, estricto=False)
        form.is_valid()
        if form.datos() == (actual if cambio else v.datos_tecnico):
            return form, None
    form = clase(post, tienda=tienda, sin_placa=v.sin_placa)
    if not form.is_valid():
        raise NoAprobado(['Revisa los campos marcados.'], form)
    return form, form.datos()


def _exigir_rack_aprobado(valores, tienda, form):
    """Lo conectado a un rack o unidad propuesto espera a que ese se apruebe."""
    pk = valores.get('rack_propuesto')
    if not pk:
        return
    propuesto = Verificacion.objects.filter(pk=pk, tienda=tienda).first()
    if propuesto is None or propuesto.estado != Estado.APROBADA or not propuesto.equipo_id:
        codigo = propuesto.codigo if propuesto else valores.get('rack_codigo', '')
        enlace = (reverse('verificaciones:revisar', args=[propuesto.pk]), codigo) if propuesto else None
        raise NoAprobado([datos_equipo.SIN_APROBAR.format(codigo=codigo)], form, enlace=enlace)


def _escribir(v, usuario, equipo, valores, form):
    """Aplica los datos aprobados al equipo (lo crea si es nuevo)."""
    nuevo = equipo.pk is None
    _exigir_rack_aprobado(valores, equipo.tienda, form)
    try:
        marca = valores.get('marca')
        if marca and not nuevo and norm.clave(marca) == norm.clave(equipo.marca):
            valores['marca'] = equipo.marca  # la misma: no se toca el catálogo ni su escritura
        elif marca:
            valores['marca'] = asegurar_marca(marca, USO_MARCA[v.tipo], usuario)
        errores = _duplicados(usuario, v.tipo, equipo, valores)
        if errores:
            raise NoAprobado(errores, form)
        datos_equipo.aplicar(equipo, valores)
        if nuevo:
            equipo.full_clean()
    except ValidationError as e:
        raise NoAprobado(e.messages, form) from e


@transaction.atomic
def aprobar(pk, usuario, post):
    """Aprueba lo enviado (o devuelto) con las correcciones que vengan en `post` y cambia el
    inventario. Si algo no pasa, lanza NoAprobado y no queda nada a medias."""
    v = _por_revisar(pk, usuario, POR_REVISAR)
    if not v.resultado:
        raise NoAprobado(['El técnico no ha dicho qué pasa con el equipo.'])
    equipo, actual, cambio, codigo = None, None, False, v.codigo
    if v.equipo_id:
        equipo = datos_equipo.MODELOS[v.tipo].objects.select_for_update().filter(pk=v.equipo_id).order_by('pk').first()
        if equipo is None:
            raise NoAprobado(['Este equipo ya no existe en el inventario.'])
        if not _visible(usuario, equipo.tienda_id):
            raise NoDisponible('Este equipo pasó a una zona que no ves.')
        if not equipo.activo and v.resultado != Resultado.NO_ESTA:
            raise NoAprobado(['Este equipo ya está inactivo en el inventario.'])
        cambio = cambio_desde_el_envio(v, equipo)
        if cambio and post.get('confirmar') != huella(equipo):
            raise NoAprobado(['El equipo cambió en el inventario después de que lo envió el técnico. '
                              'Revisa el dato actual y confirma.'], cambio=True)
        actual = datos_equipo.leer(equipo)

    if v.resultado == Resultado.NO_ESTA:
        errores = _trabajo_abierto(v.tipo, equipo)
        if errores:
            raise NoAprobado(['No se puede dejar inactivo.', *errores])
        _dar_de_baja(v.tipo, equipo, usuario)
    else:
        v.sin_placa = v.tipo != Tipo.TRAMPA and bool(post.get('sin_placa'))
        tienda = equipo.tienda if equipo else v.tienda
        form, valores = _formulario_aprobado(v, tienda, post, actual, cambio)
        if equipo is None:
            if v.tipo == Tipo.AIRE and not tienda.aires_activo:
                raise NoAprobado(['La zona de esta tienda no trabaja aires acondicionados.'], form)
            codigo, errores = _codigo_nuevo(v, usuario, post)
            if errores:
                raise NoAprobado(errores, form)
            equipo = datos_equipo.nuevo_equipo(v.tipo, tienda, codigo)
            equipo.registrado_por = v.tecnico
        if valores is not None:
            _escribir(v, usuario, equipo, valores, form)

    v.equipo_id, v.codigo, v.tienda_id = equipo.pk, equipo.id_qr, equipo.tienda_id
    v.datos_finales = datos_equipo.leer(equipo)
    v.estado = Estado.APROBADA
    v.revisada_por, v.revisada_en = usuario, timezone.now()
    v.save()
    return v


# ── Vigencia ────────────────────────────────────────────────────────────────

MESES_VIGENCIA = 6
AVISO_DIAS = 15
SITUACIONES = [('verificado', 'Verificado'), ('por_vencer', 'Por vencer'), ('vencido', 'Vencido'),
               ('por_aprobar', 'Por aprobar'), ('sin_verificar', 'Sin verificar')]
_COLORES = {'verificado': 'text-bg-success', 'por_vencer': 'text-bg-warning', 'vencido': 'text-bg-danger',
            'por_aprobar': 'text-bg-primary', 'sin_verificar': 'text-bg-secondary'}


class Situacion(NamedTuple):
    estado: str
    vence: date = None

    @property
    def etiqueta(self):
        return dict(SITUACIONES)[self.estado]

    @property
    def color(self):
        return _COLORES[self.estado]

    @property
    def aviso(self):
        if self.estado == 'vencido':
            return f'La verificación de datos venció el {self.vence:%d/%m/%Y}.'
        if self.estado == 'por_vencer':
            return f'La verificación de datos vence el {self.vence:%d/%m/%Y}.'
        return ''


def vence_el(aprobada):
    """Seis meses calendario después; si el mes no tiene ese día, el último."""
    anio, mes = divmod(aprobada.month - 1 + MESES_VIGENCIA, 12)
    anio, mes = aprobada.year + anio, mes + 1
    return date(anio, mes, min(aprobada.day, calendar.monthrange(anio, mes)[1]))


def historial(claves):
    """{(tipo, equipo_id): (hay una por aprobar, vencimiento de la última aprobada)}. Una consulta."""
    pendientes, aprobadas = set(), {}
    filas = (Verificacion.objects.filter(equipo_id__in={pk for _, pk in claves},
                                         estado__in=(Estado.ENVIADA, Estado.APROBADA))
             .values_list('tipo', 'equipo_id', 'estado', 'resultado', 'revisada_en'))
    for tipo, pk, estado, resultado, revisada_en in filas:
        if estado == Estado.ENVIADA:
            pendientes.add((tipo, pk))
        elif resultado != Resultado.NO_ESTA and revisada_en:
            aprobadas[(tipo, pk)] = max(revisada_en, aprobadas.get((tipo, pk), revisada_en))
    return {c: (c in pendientes, vence_el(timezone.localdate(aprobadas[c])) if c in aprobadas else None)
            for c in claves}


def situacion(pendiente, vence, hoy):
    if pendiente:
        return Situacion('por_aprobar', vence)
    if vence is None:
        return Situacion('sin_verificar')
    if hoy > vence:
        return Situacion('vencido', vence)
    if hoy >= vence - timedelta(days=AVISO_DIAS):
        return Situacion('por_vencer', vence)
    return Situacion('verificado', vence)


def situaciones(equipos, hoy=None):
    """{(tipo, pk): Situacion} de todos los `equipos`, sin consultas por equipo."""
    hoy = hoy or timezone.localdate()
    claves = [(datos_equipo.tipo_de_equipo(e), e.pk) for e in equipos]
    return {c: situacion(*h, hoy) for c, h in historial(claves).items()}
