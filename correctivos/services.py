"""Reglas de los informes de correctivos. Toda escritura pasa por aquí; los errores son
ValidationError con un mensaje para la persona."""
import re
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from firmas import services as firmas
from firmas.models import Metodo, Papel
from inventory.models import AireAcondicionado, CamaraFrigorifica, Nevera, PlantaElectrica, Rack
from operations import fotos

from .models import LIMITES, MAX_MATERIALES, MAX_SALTOS, Carpeta, Estado, Evento, InformeCorrectivo, TipoServicio

EDITABLES = (Estado.BORRADOR, Estado.DEVUELTO)
MOTIVO_MINIMO = 10
# Llaves foráneas del informe hacia un equipo (a lo sumo una).
CAMPOS_EQUIPO = ('rack', 'planta', 'aire', 'nevera', 'camara')

FORMATO_TICKET = 'El ticket son 6 números después de MC.'


# ─────────────────────────────────────────────────────────────────────────────
# Ticket y equipo
# ─────────────────────────────────────────────────────────────────────────────

def validar_ticket(ticket, tienda, informe=None):
    """Devuelve 'MC123456'. Acepta «123456», «mc 123456» y «MC123456»."""
    hallado = re.fullmatch(r'(?:MC)?([0-9]{6})', re.sub(r'\s+', '', str(ticket or '')).upper())
    if not hallado:
        raise ValidationError(FORMATO_TICKET)
    numero = hallado[1]
    ticket = f'MC{numero}'
    zona = tienda.zona
    if zona is None:
        raise ValidationError('Este punto de venta no tiene zona. Pide al coordinador que se la asigne.')
    if not zona.digito_ticket:
        raise ValidationError(f'La zona {zona.nombre} no tiene número de ticket. Pide que lo pongan en Zonas.')
    if numero[0] != zona.digito_ticket:
        raise ValidationError('Error: este código no es de esta zona. '
                              f'Los tickets de {zona.nombre} inician con el número {zona.digito_ticket}.')
    repetidos = InformeCorrectivo.objects.filter(ticket=ticket).select_related('tecnico')
    if informe is not None:
        repetidos = repetidos.exclude(pk=informe.pk)
    otro = repetidos.first()
    if otro:
        raise ValidationError(_repetido(ticket, otro.tecnico))
    return ticket


def _repetido(ticket, tecnico=None):
    quien = f' ({tecnico.nombre_visible})' if tecnico else ''
    return f'Ya existe un informe con el ticket {ticket}{quien}.'


def texto_rack(rack):
    return f'{rack.nombre_tipo} {rack.id_qr}'[:120]


def equipos_de(tienda):
    """[(valor, texto)] de los racks, plantas, aires, neveras y cámaras activos de la tienda."""
    if tienda is None:
        return []
    lista = [(f'rack:{r.pk}', texto_rack(r))
             for r in Rack.objects.filter(tienda=tienda, activo=True).order_by('clase', 'id_qr')]
    lista += [(f'planta:{p.pk}', f'Planta eléctrica {p.id_qr}'[:120])
              for p in PlantaElectrica.objects.filter(tienda=tienda, activo=True).order_by('id_qr')]
    lista += [(f'aire:{a.pk}', f'Aire {a.id_qr} · {a.ubicacion}'[:120])
              for a in AireAcondicionado.objects.filter(tienda=tienda, activo=True).order_by('id_qr')]
    for tipo, modelo in (('nevera', Nevera), ('camara', CamaraFrigorifica)):
        lista += [(f'{tipo}:{e.pk}', f'{e.nombre_en_lista} {e.id_qr} · {e.ubicacion}'.rstrip(' ·')[:120])
                  for e in modelo.objects.filter(tienda=tienda, activo=True).order_by('id_qr')]
    return lista


# ─────────────────────────────────────────────────────────────────────────────
# Escritura
# ─────────────────────────────────────────────────────────────────────────────

def _bloquear(informe):
    # Sin select_related: PostgreSQL no bloquea el lado opcional de un LEFT JOIN.
    fila = InformeCorrectivo.objects.select_for_update().filter(pk=informe.pk).order_by('pk').first()
    if fila is None:
        raise ValidationError('El informe no existe.')
    return fila


def _evento(informe, tipo, usuario, detalle=''):
    Evento.objects.create(informe=informe, tipo=tipo, usuario=usuario, detalle=detalle)


@transaction.atomic
def crear(tecnico, tienda, ticket, rack=None):
    ticket = validar_ticket(ticket, tienda)
    extra = {}
    if rack is not None and rack.tienda_id == tienda.pk:
        extra = {'rack': rack, 'equipo': texto_rack(rack)}
    try:
        with transaction.atomic():
            return InformeCorrectivo.objects.create(tecnico=tecnico, tienda=tienda, ticket=ticket, **extra)
    except IntegrityError:  # otra petición usó ese ticket a la vez
        raise ValidationError(_repetido(ticket))


@transaction.atomic
def guardar(informe, campos):
    """Guarda lo escrito en un borrador o devuelto. Si cambia la tienda o el ticket, se revalidan."""
    fila = _bloquear(informe)
    if fila.estado not in EDITABLES:
        raise ValidationError('El informe ya se envió; no se puede editar.')
    tienda = campos.get('tienda', fila.tienda)
    ticket = campos.get('ticket', fila.ticket)
    if tienda.pk != fila.tienda_id or ticket != fila.ticket:
        campos = {**campos, 'ticket': validar_ticket(ticket, tienda, fila)}
    for nombre, valor in campos.items():
        setattr(fila, nombre, valor)
    for equipo in (getattr(fila, campo) for campo in CAMPOS_EQUIPO):
        if equipo is not None and equipo.tienda_id != fila.tienda_id:
            raise ValidationError('Ese equipo no es de este punto de venta.')
    try:
        with transaction.atomic():
            fila.save()
    except IntegrityError:
        raise ValidationError(_repetido(fila.ticket))
    return fila


def errores_para_enviar(informe):
    """{campo: [mensajes]} con todo lo que impide finalizar el informe."""
    errores = {}

    def falta(campo, mensaje):
        errores.setdefault(campo, []).append(mensaje)

    try:
        validar_ticket(informe.ticket, informe.tienda, informe)
    except ValidationError as e:
        errores['ticket'] = e.messages

    hoy, ahora = timezone.localdate(), timezone.now()
    for campo in ('fecha_inicio', 'fecha_fin'):
        valor = getattr(informe, campo)
        if not valor:
            falta(campo, 'Escribe la fecha.')
        elif valor > hoy:
            falta(campo, 'La fecha no puede ser futura.')
    if informe.fecha_inicio and informe.fecha_fin and informe.fecha_fin < informe.fecha_inicio:
        falta('fecha_fin', 'La fecha de fin no puede ser anterior a la de inicio.')
    if informe.tipo_servicio not in TipoServicio.values:
        falta('tipo_servicio', 'Elige el tipo de servicio.')
    if not informe.equipo.strip():
        falta('equipo', 'Indica el equipo.')

    for campo, limite in LIMITES.items():
        texto = getattr(informe, campo).strip()
        if not texto:
            falta(campo, 'Este campo es obligatorio.')
        elif len(texto) > limite:
            falta(campo, f'Máximo {limite} caracteres (tiene {len(texto)}).')
        elif texto.count('\n') > MAX_SALTOS:
            falta(campo, f'Máximo {MAX_SALTOS} saltos de línea.')

    if informe.uso_materiales is None:
        falta('uso_materiales', 'Responde si usaste materiales.')
    elif informe.uso_materiales:
        if not 1 <= len(informe.materiales) <= MAX_MATERIALES:
            falta('materiales', f'Escribe de 1 a {MAX_MATERIALES} materiales.')
        elif not all(_material_completo(m) for m in informe.materiales):
            falta('materiales', 'Cada material lleva descripción, cantidad mayor que 0 y unidad.')

    if informe.paro is None:
        falta('paro', 'Responde si el equipo paró.')
    elif informe.paro:
        if not informe.paro_desde:
            falta('paro_desde', 'Escribe cuándo paró.')
        elif informe.paro_desde > ahora:
            falta('paro_desde', 'No puede ser una hora futura.')
        if informe.paro_hasta:
            if informe.paro_hasta > ahora:
                falta('paro_hasta', 'No puede ser una hora futura.')
            elif informe.paro_desde and informe.paro_hasta < informe.paro_desde:
                falta('paro_hasta', 'No puede ser antes de cuando paró.')

    if informe.producto_perdido is None:
        falta('producto_perdido', 'Responde si hubo producto perdido.')
    elif informe.producto_perdido and not informe.producto_detalle.strip():
        falta('producto_detalle', 'Escribe qué producto y cuánto.')

    aviso = fotos.aviso_faltantes(informe)
    if aviso:
        falta('fotos', aviso)
    return errores


def _material_completo(material):
    try:
        cantidad = Decimal(material.get('cantidad') or '0')
    except InvalidOperation:
        return False
    return bool(material.get('descripcion') and material.get('unidad')) and cantidad > 0


@transaction.atomic
def enviar(informe, usuario):
    """Finaliza el informe: queda en revisión y, si el técnico ya tiene su firma, firmado."""
    fila = _bloquear(informe)
    if fila.tecnico_id != usuario.pk:
        raise ValidationError('Solo quien hizo el informe puede finalizarlo.')
    if fila.estado not in EDITABLES:
        raise ValidationError('El informe ya se envió.')
    errores = errores_para_enviar(fila)
    if errores:
        raise ValidationError(errores)
    tipo = Evento.Tipo.REENVIADO if fila.estado == Estado.DEVUELTO else Evento.Tipo.ENVIADO
    fila.estado, fila.enviado_en, fila.motivo_devolucion = Estado.EN_REVISION, timezone.now(), ''
    fila.save()
    _evento(fila, tipo, usuario)
    firmas.firmar_cierre(fila, usuario)
    return fila


def _por_revisar(informe, usuario):
    fila = _bloquear(informe)
    if firmas.papel_de(usuario, fila) != Papel.COORDINADOR:
        raise ValidationError('Solo el coordinador encargado de la zona puede aprobar o devolver.')
    if fila.estado != Estado.EN_REVISION:
        raise ValidationError('El informe no está en revisión.')
    return fila


@transaction.atomic
def aprobar(informe, usuario, es_use, afecta_sgen, metodo=Metodo.CONTRASENA):
    """Clasifica y firma en la misma transacción. Un equipo USE siempre afecta el SGEn."""
    fila = _por_revisar(informe, usuario)
    if not fila.firmas.filter(papel=Papel.EJECUTA).exists():
        raise ValidationError('Falta la firma del técnico.')
    if es_use:
        afecta_sgen = True
    if es_use is None or afecta_sgen is None:
        raise ValidationError('Responde si el equipo es USE y si afecta el SGEn.')
    fila.es_use, fila.afecta_sgen = bool(es_use), bool(afecta_sgen)
    fila.estado, fila.aprobado_por, fila.aprobado_en = Estado.APROBADO, usuario, timezone.now()
    fila.save()
    _evento(fila, Evento.Tipo.APROBADO, usuario, f'Carpeta {Carpeta(fila.carpeta).label}')
    firmas.firmar(fila, usuario, metodo)
    return fila


@transaction.atomic
def devolver(informe, usuario, motivo):
    """Regresa el informe al técnico y anula su firma: tendrá que corregir y firmar otra vez."""
    fila = _por_revisar(informe, usuario)
    motivo = (motivo or '').strip()
    if len(motivo) < MOTIVO_MINIMO:
        raise ValidationError(f'Escribe el motivo (mínimo {MOTIVO_MINIMO} caracteres).')
    detalle = motivo
    firma = fila.firmas.filter(papel=Papel.EJECUTA).first()  # la única posible en revisión
    if firma:
        detalle += f'\nSe anuló la firma de {firma.nombre} (código {firma.huella[:12]}).'
        firma.delete()
    fila.estado, fila.motivo_devolucion = Estado.DEVUELTO, motivo
    fila.save()
    _evento(fila, Evento.Tipo.DEVUELTO, usuario, detalle)
    return fila


@transaction.atomic
def eliminar(informe, usuario):
    fila = _bloquear(informe)
    if fila.tecnico_id != usuario.pk or fila.estado != Estado.BORRADOR:
        raise ValidationError('Solo puedes eliminar tus borradores.')
    fila.delete()
