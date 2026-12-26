"""Reglas de aceptación y firma. Único punto de verdad de quién firma qué."""
import base64
import hashlib
import io
import json
from datetime import date, datetime, time, timezone as dt_timezone
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from PIL import Image

from correctivos.models import Estado as EstadoCorrectivo, InformeCorrectivo
from inventory.models import RegistroPlanta, Zona
from operations.models import RegistroActividad, VisitaAires
from planning.models import EstadoOrden
from servicios.models import OrdenServicio
from users.models import Rol, Tecnico
from users.zonas import zona_visible

from . import documentos
from .models import Aceptacion, FirmaDibujada, FirmaInforme, Metodo, Papel, VersionDocumento

ESQUEMA = 1

# tipo -> (modelo, campo en FirmaInforme)
TIPOS = {
    'rack': (RegistroActividad, 'registro_rack'),
    'planta': (RegistroPlanta, 'registro_planta'),
    'aires': (VisitaAires, 'registro_aires'),
    'servicio': (OrdenServicio, 'orden_servicio'),
    'correctivo': (InformeCorrectivo, 'correctivo'),
}


def tipo_de(registro):
    for tipo, (modelo, _) in TIPOS.items():
        if isinstance(registro, modelo):
            return tipo
    raise ValueError(f'Registro sin firma: {registro!r}')


# ─────────────────────────────────────────────────────────────────────────────
# Aceptación de los textos
# ─────────────────────────────────────────────────────────────────────────────

def _aceptaciones(usuario, tipo):
    """Aceptaciones sin retirar de la versión vigente de un documento."""
    doc = documentos.DOCUMENTOS[tipo]
    return Aceptacion.objects.filter(usuario=usuario, retirada_en=None, documento__tipo=tipo,
                                     documento__version=doc.version, documento__huella=doc.huella)


def faltantes(usuario):
    """Los tipos obligatorios que no ha aceptado en su versión vigente."""
    return [t for t in documentos.OBLIGATORIOS if not _aceptaciones(usuario, t).exists()]


def ha_aceptado(usuario):
    return not faltantes(usuario)


def autoriza_dibujo(usuario):
    return _aceptaciones(usuario, documentos.DIBUJO).exists()


@transaction.atomic
def aceptar(usuario, tipos):
    Tecnico.objects.select_for_update().filter(pk=usuario.pk).order_by('pk').first()  # doble envío
    for tipo in tipos:
        if _aceptaciones(usuario, tipo).exists():
            continue
        doc = documentos.DOCUMENTOS[tipo]
        version, _ = VersionDocumento.objects.get_or_create(
            tipo=tipo, version=doc.version, huella=doc.huella, defaults={'texto': doc.texto})
        Aceptacion.objects.create(usuario=usuario, documento=version, nombre=usuario.nombre_visible)


# ─────────────────────────────────────────────────────────────────────────────
# Firma dibujada
# ─────────────────────────────────────────────────────────────────────────────

PESO_MAXIMO = 400 * 1024
PREFIJO = 'data:image/png;base64,'
TRAZO_MINIMO = 150  # píxeles oscuros; menos es un punto o un roce


def _procesar_dibujo(data_url):
    """(bytes PNG, ancho, alto) recortado al trazo sobre fondo blanco."""
    invalida = ValidationError('La firma no es una imagen válida. Bórrala y vuelve a firmar.')
    if not isinstance(data_url, str) or not data_url.startswith(PREFIJO):
        raise invalida
    grande = ValidationError('La imagen de la firma es demasiado grande.')
    if len(data_url) > PESO_MAXIMO * 4 // 3 + len(PREFIJO) + 8:
        raise grande
    try:
        datos = base64.b64decode(data_url[len(PREFIJO):], validate=True)
        if len(datos) > PESO_MAXIMO:
            raise grande
        imagen = Image.open(io.BytesIO(datos), formats=['PNG'])
        if imagen.width > 2000 or imagen.height > 1200:
            raise grande
        imagen = imagen.convert('RGBA')
    except ValidationError:
        raise
    except Exception:  # base64 roto, archivo que no es PNG o dañado
        raise invalida
    fondo = Image.new('RGBA', imagen.size, 'white')
    gris = Image.alpha_composite(fondo, imagen).convert('L')
    trazo = gris.point(lambda p: 255 if p < 200 else 0)
    caja = trazo.getbbox()
    if not caja or trazo.histogram()[255] < TRAZO_MINIMO:
        raise ValidationError('La firma está en blanco o casi sin trazo. Firma dentro del recuadro.')
    margen = 10
    gris = gris.crop((max(caja[0] - margen, 0), max(caja[1] - margen, 0),
                      min(caja[2] + margen, gris.width), min(caja[3] + margen, gris.height)))
    gris.thumbnail((600, 240), Image.LANCZOS)
    salida = io.BytesIO()
    gris.save(salida, 'PNG', optimize=True)
    return salida.getvalue(), gris.width, gris.height


def _descartar(dibujos):
    """Las que respaldan una firma se conservan inactivas; las demás se borran."""
    for dibujo in dibujos.defer('imagen'):
        if dibujo.firmas.exists():
            dibujo.activa = False
            dibujo.save(update_fields=['activa'])
        else:
            dibujo.delete()


@transaction.atomic
def guardar_dibujo(usuario, data_url):
    Tecnico.objects.select_for_update().filter(pk=usuario.pk).order_by('pk').first()
    autorizacion = _aceptaciones(usuario, documentos.DIBUJO).first()
    if not autorizacion:
        raise ValidationError('Primero autoriza el uso de tu firma dibujada.')
    png, ancho, alto = _procesar_dibujo(data_url)
    _descartar(FirmaDibujada.objects.filter(usuario=usuario, activa=True))
    return FirmaDibujada.objects.create(usuario=usuario, imagen=png, ancho=ancho, alto=alto,
                                        autorizacion=autorizacion)


def dibujo_vigente(usuario):
    """La firma dibujada con la que se firma hoy (activa y autorizada), o None."""
    if not autoriza_dibujo(usuario):
        return None
    return FirmaDibujada.objects.filter(usuario=usuario, activa=True).defer('imagen').first()


@transaction.atomic
def retirar_dibujo(usuario):
    Tecnico.objects.select_for_update().filter(pk=usuario.pk).order_by('pk').first()
    _descartar(FirmaDibujada.objects.filter(usuario=usuario, activa=True))
    Aceptacion.objects.filter(usuario=usuario, documento__tipo=documentos.DIBUJO, retirada_en=None).update(
        retirada_en=timezone.now())


# ─────────────────────────────────────────────────────────────────────────────
# Huella del contenido
# ─────────────────────────────────────────────────────────────────────────────

# Listas explícitas: nada de estado, notas ni lo que la programación cambia después del cierre.
# La tienda va por su id: corregir su nombre o su código no altera los informes.
_CAMPOS = {
    'rack': ('tipo_actividad', 'hora_inicio', 'hora_fin', 'datos_entrada', 'datos_salida', 'observaciones',
             'tecnico_id', 'rack__id_qr', 'rack__tienda_id'),
    'planta': (
        'tecnico_id', 'fecha', 'hora_inicio', 'hora_fin', 'planta__id_qr', 'planta__tienda_id',
        'bateria_cantidad', 'bateria_modelo', 'bateria_fecha_instalacion', 'bateria_estado_cargador',
        'bateria_nivel_carga', 'fugas_aceite_combustible', 'nivel_combustible', 'tipo_radiador',
        'nivel_agua_radiador', 'nivel_aceite', 'horas_funcionamiento', 'obstruccion', 'voltaje_l1l2',
        'voltaje_l2l3', 'voltaje_l1l3', 'voltaje_l1n', 'voltaje_l2n', 'voltaje_l3n', 'amperaje_a1', 'amperaje_a2',
        'amperaje_a3', 'voltaje_generador', 'frecuencia_hz', 'rpm', 'voltaje_dc_cargador', 'arranque_vacio',
        'prueba_transferencia_carga', 'observaciones',
    ),
    'aires': ('hora_inicio', 'hora_fin', 'observaciones', 'tecnico_id', 'tienda_id'),
    'servicio': ('ticket', 'tipo', 'iniciada_en', 'completada_en', 'ejecutado_por', 'ejecutado_usuario_id',
                 'observaciones', 'datos', 'tienda_id'),
    # Lo que escribe el técnico. La clasificación (USE y SGEn) y la aprobación llegan después de
    # su firma: si entraran en la huella, aprobar lo marcaría como alterado.
    'correctivo': ('ticket', 'tienda_id', 'tecnico_id', 'equipo', 'fecha_inicio', 'fecha_fin', 'tipo_servicio',
                   'descripcion', 'diagnostico', 'trabajo', 'conclusiones', 'uso_materiales', 'materiales', 'paro',
                   'paro_desde', 'paro_hasta', 'producto_perdido', 'producto_detalle', 'enviado_en'),
}


def _a_json(valor):
    if isinstance(valor, datetime):
        return valor.astimezone(dt_timezone.utc).isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    if isinstance(valor, Decimal):
        return str(valor)
    raise TypeError(type(valor))


def huella(registro):
    """SHA-256 de lo que dice el informe, leído de la base de datos."""
    tipo = tipo_de(registro)
    modelo = TIPOS[tipo][0]
    contenido = {'esquema': ESQUEMA, 'tipo': tipo, 'id': registro.pk,
                 'campos': modelo.objects.filter(pk=registro.pk).values(*_CAMPOS[tipo]).get()}
    if tipo == 'aires':
        contenido['revisiones'] = list(registro.revisiones.order_by('pk')
                                       .values_list('aire__id_qr', 'revisado', 'motivo', 'datos'))
    elif tipo == 'servicio':
        contenido['items'] = [
            [rack or trampa, hecho, motivo, datos] for rack, trampa, hecho, motivo, datos in
            registro.items.order_by('pk').values_list('rack__id_qr', 'trampa__id_qr', 'hecho', 'motivo', 'datos')]
    contenido['fotos'] = [
        [momento, hashlib.sha256(bytes(imagen)).hexdigest()] for momento, imagen in
        registro.fotos.order_by('pk').values_list('momento', 'imagen').iterator(chunk_size=2)]
    texto = json.dumps(contenido, default=_a_json, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(texto.encode('utf-8')).hexdigest()


# ─────────────────────────────────────────────────────────────────────────────
# Quién firma
# ─────────────────────────────────────────────────────────────────────────────

def cerrado(registro):
    if isinstance(registro, OrdenServicio):
        # Mismo criterio de servicios.views._hay_pdf: lo marcado como hecho por fuera no tiene informe.
        return registro.completada and not registro.fecha_realizada
    return registro.cerrado


def _desde():
    return timezone.make_aware(datetime.combine(settings.FIRMAS_DESDE, time.min))


def lleva_firma(registro):
    """Si se finalizó cuando ya había firma electrónica. En los anteriores no se pide ni se pone."""
    fin = registro.completada_en if isinstance(registro, OrdenServicio) else registro.hora_fin
    return bool(fin and fin >= _desde())


def tienda_de(registro):
    if isinstance(registro, RegistroActividad):
        return registro.rack.tienda
    if isinstance(registro, RegistroPlanta):
        return registro.planta.tienda
    return registro.tienda


def _ejecutor_id(registro):
    return registro.ejecutado_usuario_id if isinstance(registro, OrdenServicio) else registro.tecnico_id


def _coordinador_de_zona(zona):
    if zona is None:
        return None
    encargado = zona.encargado
    if encargado and encargado.activo and encargado.is_active:
        return encargado
    otros = list(Tecnico.objects.filter(zonas=zona, rol=Rol.COORDINADOR, activo=True, is_active=True)[:2])
    return otros[0] if len(otros) == 1 else None


def coordinador_de(tienda):
    return _coordinador_de_zona(tienda.zona)


def jefe():
    jefes = list(Tecnico.objects.filter(rol=Rol.JEFE, activo=True, is_active=True)[:2])
    return jefes[0] if len(jefes) == 1 else None


def _papel(usuario, ejecutor_id, zona_id, coordinador):
    """`coordinador`: función que devuelve el de la zona (solo se consulta si hace falta)."""
    if not (usuario.is_authenticated and usuario.is_active and usuario.activo):
        return None
    if ejecutor_id == usuario.pk:
        return Papel.EJECUTA.value
    if usuario.rol == Rol.JEFE:
        return Papel.JEFE.value
    encargado = coordinador()
    if encargado and encargado.pk == usuario.pk and zona_visible(usuario, zona_id):
        return Papel.COORDINADOR.value
    return None


def papel_de(usuario, registro):
    tienda = tienda_de(registro)
    return _papel(usuario, _ejecutor_id(registro), tienda.zona_id, lambda: coordinador_de(tienda))


def _cargo(usuario, papel, registro):
    if papel == Papel.JEFE:
        return 'Jefe de Mantenimiento'
    if papel == Papel.COORDINADOR:
        return f'Coordinador · {tienda_de(registro).zona.nombre}'
    if usuario.rol == Rol.CONTRATISTA:
        return f'Contratista · {usuario.empresa.nombre}' if usuario.empresa else 'Contratista'
    return 'Técnico'


def firmar(registro, usuario, metodo):
    """Firma el papel que le corresponde a `usuario`. Si ese papel ya está firmado
    devuelve la firma existente (que puede ser de otra persona)."""
    modelo, campo = TIPOS[tipo_de(registro)]
    with transaction.atomic():
        # Sin select_related: PostgreSQL no bloquea el lado opcional de un LEFT JOIN.
        bloqueado = modelo.objects.select_for_update().filter(pk=registro.pk).order_by('pk').first()
        if bloqueado is None:
            raise ValidationError('El informe no existe.')
        if not cerrado(bloqueado):
            raise ValidationError('El informe todavía no está cerrado.')
        if not lleva_firma(bloqueado):
            raise ValidationError('Es anterior a las firmas electrónicas: no necesita firma.')
        if not ha_aceptado(usuario):
            raise ValidationError('Primero acepta el aviso de datos y las condiciones de firma.')
        papel = papel_de(usuario, bloqueado)
        if not papel:
            raise ValidationError('No te corresponde firmarlo.')
        if isinstance(bloqueado, InformeCorrectivo) and papel != Papel.EJECUTA and not bloqueado.aprobado:
            raise ValidationError('Primero lo aprueba el coordinador.')
        firmadas = FirmaInforme.objects.filter(**{campo: bloqueado}, papel=papel)
        existente = firmadas.first()
        if existente:
            return existente
        dibujo = dibujo_vigente(usuario)
        try:
            with transaction.atomic():
                return FirmaInforme.objects.create(
                    **{campo: bloqueado}, papel=papel, usuario=usuario, nombre=usuario.nombre_visible,
                    cargo=_cargo(usuario, papel, bloqueado)[:200], metodo=metodo, huella=huella(bloqueado),
                    esquema=ESQUEMA, dibujo=dibujo,
                    acuerdo=_aceptaciones(usuario, documentos.CONDICIONES).select_related('documento')
                    .first().documento)
        except IntegrityError:  # otra petición firmó ese papel a la vez
            existente = firmadas.first()
            if existente is None:
                raise
            return existente


def firmar_cierre(registro, usuario):
    """La firma de quien ejecuta, al finalizar. Sin aceptación o sin firma dibujada vigente queda
    pendiente y el cierre sigue."""
    if (not ha_aceptado(usuario) or dibujo_vigente(usuario) is None
            or papel_de(usuario, registro) != Papel.EJECUTA):
        return None
    try:
        return firmar(registro, usuario, Metodo.SESION)
    except ValidationError:
        return None


# ─────────────────────────────────────────────────────────────────────────────
# PDF, listado y pendientes
# ─────────────────────────────────────────────────────────────────────────────

def _medidas_cm(ancho, alto):
    escala = min(5.0 / ancho, 1.1 / alto)
    return f'{ancho * escala:.2f}', f'{alto * escala:.2f}'


def cajas_pdf(registro):
    """Las tres cajas de firma del PDF: ejecuta, coordinador y jefe."""
    firmas = {f.papel: f for f in registro.firmas.select_related('dibujo')}
    actual = huella(registro) if firmas else None
    es_servicio = isinstance(registro, OrdenServicio)
    pide_firma = lleva_firma(registro)

    def esperado(papel):
        if not pide_firma and papel != Papel.EJECUTA:
            return ''  # informe anterior: la línea queda en blanco, como siempre salió
        if papel == Papel.EJECUTA:
            if not es_servicio:
                return registro.tecnico.nombre_visible
            if registro.ejecutado_usuario:
                return registro.ejecutado_usuario.nombre_visible
            return registro.ejecutado_por or registro.asignado
        if papel == Papel.COORDINADOR:
            persona = coordinador_de(tienda_de(registro))
            return persona.nombre_visible if persona else 'Sin coordinador asignado'
        persona = jefe()
        return persona.nombre_visible if persona else 'Sin jefe asignado'

    cajas = []
    for papel in Papel:
        firma = firmas.get(papel.value)
        if papel == Papel.EJECUTA:
            contratista = (firma.cargo.startswith('Contratista') if firma
                           else es_servicio and bool(registro.empresa_id))
            rotulo = 'Contratista responsable' if contratista else 'Técnico responsable'
        else:
            rotulo = 'Coordinador de Mantenimiento' if papel == Papel.COORDINADOR else 'Jefe de Mantenimiento'
        caja = {'rotulo': rotulo, 'firmada': bool(firma), 'pendiente': pide_firma and not firma, 'nombre': firma.nombre if firma else esperado(papel)}
        if firma:
            caja.update(fecha=firma.firmada_en, codigo=firma.huella[:12],
                        alterado=firma.esquema == ESQUEMA and firma.huella != actual)
            if firma.dibujo:
                d = firma.dibujo
                caja['imagen'] = 'data:image/png;base64,' + base64.b64encode(bytes(d.imagen)).decode('ascii')
                caja['ancho_cm'], caja['alto_cm'] = _medidas_cm(d.ancho, d.alto)
        cajas.append(caja)
    return cajas


# Lo mínimo para saber en qué estado está cada fila del listado.
_DATOS_FILA = {
    'rack': ('cerrado', 'hora_fin', 'tecnico_id', 'rack__tienda__zona_id'),
    'planta': ('cerrado', 'hora_fin', 'tecnico_id', 'planta__tienda__zona_id'),
    'aires': ('cerrado', 'hora_fin', 'tecnico_id', 'tienda__zona_id'),
    'servicio': ('estado', 'fecha_realizada', 'completada_en', 'ejecutado_usuario_id', 'tienda__zona_id', 'empresa_id'),
    'correctivo': ('estado', 'enviado_en', 'tecnico_id', 'tienda__zona_id'),
}


def marcar_firmas(filas, usuario):
    """Pone en cada fila `tipo_informe`, `firmas_estado` y `puedo_firmar`, con
    consultas por tipo (no por fila). Lo abierto o externo no lleva firmas."""
    filas = list(filas)
    por_tipo = {}
    for fila in filas:
        fila.tipo_informe = tipo_de(fila)
        fila.firmas_estado, fila.puedo_firmar = [], False
        por_tipo.setdefault(fila.tipo_informe, []).append(fila)

    datos, firmas = {}, {}
    for tipo, grupo in por_tipo.items():
        modelo, campo = TIPOS[tipo]
        pks = [f.pk for f in grupo]
        datos[tipo] = {d['pk']: d for d in modelo.objects.filter(pk__in=pks).order_by().values('pk', *_DATOS_FILA[tipo])}
        for f in FirmaInforme.objects.filter(**{f'{campo}_id__in': pks}).order_by().values(
                f'{campo}_id', 'papel', 'nombre', 'firmada_en'):
            firmas.setdefault((tipo, f[f'{campo}_id']), {})[f['papel']] = f

    todos = [d for grupo in datos.values() for d in grupo.values()]
    zonas = Zona.objects.select_related('encargado').in_bulk(
        {v for d in todos for k, v in d.items() if k.endswith('zona_id') and v})
    ejecutores = Tecnico.objects.in_bulk(
        {d.get('tecnico_id') or d.get('ejecutado_usuario_id') for d in todos} - {None})
    coordinadores = {}

    def coordinador(zona_id):
        if zona_id not in coordinadores:
            coordinadores[zona_id] = _coordinador_de_zona(zonas.get(zona_id))
        return coordinadores[zona_id]

    el_jefe = jefe() if filas else None
    desde = _desde()

    for fila in filas:
        d = datos[fila.tipo_informe].get(fila.pk)
        if not d:
            continue
        if fila.tipo_informe == 'servicio':
            if d['estado'] != EstadoOrden.COMPLETADA or d['fecha_realizada']:
                continue
            ejecutor_id = d['ejecutado_usuario_id']
        elif fila.tipo_informe == 'correctivo':
            if d['estado'] in (EstadoCorrectivo.BORRADOR, EstadoCorrectivo.DEVUELTO):
                continue
            ejecutor_id = d['tecnico_id']
        else:
            if not d['cerrado']:
                continue
            ejecutor_id = d['tecnico_id']
        zona_id = next(v for k, v in d.items() if k.endswith('zona_id'))
        hechas = firmas.get((fila.tipo_informe, fila.pk), {})
        fin = d[{'servicio': 'completada_en', 'correctivo': 'enviado_en'}.get(fila.tipo_informe, 'hora_fin')]
        pide_firma = bool(fin and fin >= desde)
        ejecutor = ejecutores.get(ejecutor_id)
        encargado = coordinador(zona_id)
        esperados = {
            'ejecuta': ('Contratista' if d.get('empresa_id') else 'Técnico',
                        ejecutor.nombre_visible if ejecutor else ''),
            'coordinador': ('Coordinador', encargado.nombre_visible if encargado else 'Sin coordinador asignado'),
            'jefe': ('Jefe', el_jefe.nombre_visible if el_jefe else 'Sin jefe asignado'),
        }
        for papel, (etiqueta, nombre) in esperados.items():
            f = hechas.get(papel)
            if not f and not pide_firma:
                continue
            fila.firmas_estado.append({
                'papel': papel, 'etiqueta': etiqueta, 'nombre': f['nombre'] if f else nombre,
                'firmada': bool(f), 'fecha': f['firmada_en'] if f else None})
        papel = _papel(usuario, ejecutor_id, zona_id, lambda: encargado)
        fila.puedo_firmar = pide_firma and bool(papel) and papel not in hechas
        if fila.tipo_informe == 'correctivo':
            # El coordinador firma al aprobar (en el detalle) y el jefe, solo lo aprobado.
            fila.puedo_firmar = fila.puedo_firmar and (
                papel == Papel.EJECUTA or (papel == Papel.JEFE and d['estado'] == EstadoCorrectivo.APROBADO))
    return filas


def pendientes_de(usuario):
    """Informes cerrados, desde que hay firma electrónica, a los que les falta la de `usuario`."""
    desde = _desde()
    bases = {
        'racks': (RegistroActividad.objects.filter(cerrado=True, hora_fin__gte=desde), 'tecnico', 'rack__tienda__zona_id'),
        'plantas': (RegistroPlanta.objects.filter(cerrado=True, hora_fin__gte=desde), 'tecnico', 'planta__tienda__zona_id'),
        'aires': (VisitaAires.objects.filter(cerrado=True, hora_fin__gte=desde), 'tecnico', 'tienda__zona_id'),
        'servicios': (OrdenServicio.objects.filter(estado=EstadoOrden.COMPLETADA, fecha_realizada=None,
                                                  completada_en__gte=desde),
                      'ejecutado_usuario', 'tienda__zona_id'),
    }
    zonas = None
    if usuario.rol in (Rol.COORDINADOR, Rol.COORDINADOR_TRANSVERSAL):
        zonas = [z.pk for z in Zona.objects.select_related('encargado')
                 if (c := _coordinador_de_zona(z)) and c.pk == usuario.pk and zona_visible(usuario, z.pk)]
    resultado = {}
    for clave, (qs, ejecutor, ruta_zona) in bases.items():
        if usuario.rol == Rol.JEFE:
            qs = qs.exclude(firmas__papel=Papel.JEFE)
        elif zonas is not None:
            qs = qs.filter(**{f'{ruta_zona}__in': zonas}).exclude(firmas__papel=Papel.COORDINADOR)
        elif usuario.rol in (Rol.TECNICO, Rol.CONTRATISTA):
            qs = qs.filter(**{ejecutor: usuario}).exclude(firmas__papel=Papel.EJECUTA)
        else:
            qs = qs.none()
        resultado[clave] = qs
    return resultado


def correctivos_pendientes_de(usuario):
    """Correctivos sin la firma que `usuario` puede poner fuera del detalle: el técnico, los que
    envió; el jefe, los aprobados. El coordinador firma al aprobar. No entran en `pendientes_de`
    porque Reportes no lista correctivos."""
    qs = InformeCorrectivo.objects.filter(enviado_en__gte=_desde())
    if usuario.rol == Rol.JEFE:
        return qs.filter(estado=EstadoCorrectivo.APROBADO).exclude(firmas__papel=Papel.JEFE)
    if usuario.rol == Rol.TECNICO:
        return (qs.filter(tecnico=usuario, estado__in=(EstadoCorrectivo.EN_REVISION, EstadoCorrectivo.APROBADO))
                .exclude(firmas__papel=Papel.EJECUTA))
    return qs.none()
