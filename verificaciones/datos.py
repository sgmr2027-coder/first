"""Los datos de un equipo como diccionario JSON, para proponer cambios y comparar antes y después.

`leer(equipo)` no escribe nada. `aplicar(equipo, datos)` es el camino contrario y es lo único que
toca el inventario: solo lo llama la aprobación. Ninguno de los dos maneja código, tienda, clase
ni activo. Las llaves son las mismas de los formularios (verificaciones/forms.py), más las filas:
`compresores` (rack), `modulos` (nevera) o `evaporadores` (cámara).
"""
from django.core.exceptions import ValidationError
from django.db import models, transaction

from inventory.models import (
    AireAcondicionado, CamaraFrigorifica, Compresor, Nevera, PlantaElectrica, Rack,
)
from servicios.models import TrampaGrasa

from .models import Estado, Tipo, Verificacion

MODELOS = {
    Tipo.RACK: Rack, Tipo.UNIDAD: Rack, Tipo.PLANTA: PlantaElectrica, Tipo.AIRE: AireAcondicionado,
    Tipo.TRAMPA: TrampaGrasa, Tipo.NEVERA: Nevera, Tipo.CAMARA: CamaraFrigorifica,
}

_PLACA = ('marca', 'modelo', 'serie', 'ubicacion')
_FRIO = (*_PLACA, 'conexion', 'defrost')
# Campos que se copian tal cual entre el equipo y el diccionario.
CAMPOS = {
    Tipo.RACK: (*_PLACA, 'refigerante', 'compresores_media', 'compresores_baja'),
    Tipo.UNIDAD: (*_PLACA, 'refigerante', 'potencia_hp', 'capacidad_btu', 'voltaje', 'fases',
                  'corriente_nominal', 'corriente_maxima'),
    Tipo.PLANTA: (*_PLACA, 'capacidad_kva'),
    Tipo.AIRE: (*_PLACA, 'tipo', 'capacidad_btu', 'refigerante', 'voltaje', 'fases'),
    Tipo.TRAMPA: ('ubicacion', 'capacidad_litros'),
    Tipo.NEVERA: (*_FRIO, 'forma', 'forma_otra', *Nevera.CAMPOS_COMPRESOR),
    Tipo.CAMARA: (*_FRIO, 'temperatura'),
}
# Nombre de las filas de cada tipo (y del atributo del equipo).
FILAS = {Tipo.RACK: 'compresores', Tipo.NEVERA: 'modulos', Tipo.CAMARA: 'evaporadores'}
SIN_APROBAR = 'Primero hay que aprobar el equipo {codigo}, al que está conectado.'


def tipo_de_equipo(equipo):
    if isinstance(equipo, Rack):
        return Tipo.UNIDAD if equipo.es_unidad else Tipo.RACK
    for tipo, modelo in MODELOS.items():
        if isinstance(equipo, modelo):
            return tipo
    raise ValueError('Equipo no válido.')


def equipos_de_tipo(tipo):
    """Los equipos activos de ese tipo (racks y unidades comparten tabla)."""
    qs = MODELOS[tipo].objects.filter(activo=True)
    return qs.filter(clase=tipo) if MODELOS[tipo] is Rack else qs


def numero_texto(valor):
    """Los decimales viajan como texto con dos cifras para que comparar sea exacto."""
    return None if valor is None else f'{valor:.2f}'


def _leer_campo(equipo, nombre):
    campo = equipo._meta.get_field(nombre)
    valor = getattr(equipo, nombre)
    if isinstance(campo, models.DecimalField):
        return numero_texto(None if valor is None else campo.to_python(valor))
    if valor is None and isinstance(campo, models.CharField):
        return ''
    return valor


def _fila_frio(fila):
    return {'numero': fila.numero, 'medida_m': numero_texto(fila.medida_m), 'motores': fila.motores,
            'vatiaje': numero_texto(fila.vatiaje), 'voltaje': fila.voltaje}


def leer(equipo):
    tipo = tipo_de_equipo(equipo)
    datos = {nombre: _leer_campo(equipo, nombre) for nombre in CAMPOS[tipo]}
    if tipo in (Tipo.RACK, Tipo.UNIDAD):
        filas = sorted(equipo.detalles_compresores.all(),
                       key=lambda c: (c.temperatura != Compresor.Temperatura.MEDIA, c.numero))
        if tipo == Tipo.UNIDAD:
            compresor = filas[0] if filas else None
            media = (Compresor.Temperatura.MEDIA if equipo.compresores_media
                     else Compresor.Temperatura.BAJA if equipo.compresores_baja else '')
            datos['temperatura'] = compresor.temperatura if compresor else str(media)
            datos['compresor_modelo'] = compresor.modelo if compresor else ''
            datos['compresor_serie'] = compresor.serie if compresor else ''
        else:
            datos['compresores'] = [
                {'numero': c.numero, 'temperatura': c.temperatura, 'modelo': c.modelo, 'serie': c.serie}
                for c in filas]
    if tipo in (Tipo.NEVERA, Tipo.CAMARA):
        datos['rack'] = equipo.rack_id
        datos['rack_propuesto'] = None
        datos['rack_codigo'] = equipo.rack.id_qr if equipo.rack_id else ''
        datos[FILAS[tipo]] = [_fila_frio(f) for f in getattr(equipo, FILAS[tipo]).order_by('numero')]
    return datos


def nuevo_equipo(tipo, tienda, id_qr):
    """El equipo (sin guardar) sobre el que se aplica una propuesta de equipo nuevo."""
    extra = {'clase': tipo} if MODELOS[tipo] is Rack else {}
    return MODELOS[tipo](tienda=tienda, id_qr=id_qr, **extra)


def _rack_de(equipo, datos):
    """El rack o la unidad de la conexión; None si no lleva."""
    propuesto = datos.get('rack_propuesto')
    pk = datos.get('rack')
    if propuesto:
        v = Verificacion.objects.filter(pk=propuesto, tienda_id=equipo.tienda_id).first()
        if v is None or v.estado != Estado.APROBADA or v.equipo_id is None:
            codigo = v.codigo if v else datos.get('rack_codigo') or ''
            raise ValidationError({'rack': SIN_APROBAR.format(codigo=codigo)})
        pk = v.equipo_id
    if not pk:
        return None
    rack = Rack.objects.filter(pk=pk, tienda_id=equipo.tienda_id, clase=datos.get('conexion'), activo=True).first()
    if rack is None:
        raise ValidationError({'rack': 'El rack o la unidad ya no está disponible en esta tienda.'})
    return rack


def _aplicar_filas(relacion, filas):
    """Actualiza las filas por número, crea las que faltan y borra las que sobran."""
    actuales = {f.numero: f for f in relacion.all()}
    numeros = []
    for fila in filas:
        obj = actuales.get(fila['numero']) or relacion.model(**{relacion.field.name: relacion.instance})
        for nombre, valor in fila.items():
            setattr(obj, nombre, valor)
        obj.save()  # completo: el compresor recalcula su clave de serial
        numeros.append(fila['numero'])
    relacion.exclude(numero__in=numeros).delete()


@transaction.atomic
def aplicar(equipo, datos):
    """Escribe en `equipo` las llaves presentes en `datos` y lo guarda. No valida: eso lo hacen
    los formularios, y la marca debe estar ya en el catálogo (la crea la aprobación)."""
    tipo = tipo_de_equipo(equipo)
    for nombre in CAMPOS[tipo]:
        if nombre in datos:
            campo = equipo._meta.get_field(nombre)
            valor = datos[nombre]
            if valor in (None, ''):
                valor = '' if isinstance(campo, models.CharField) else None
            else:
                valor = campo.to_python(valor)
            setattr(equipo, nombre, valor)
    if tipo in (Tipo.NEVERA, Tipo.CAMARA) and 'conexion' in datos:
        equipo.rack = _rack_de(equipo, datos)
    if tipo == Tipo.UNIDAD and datos.get('temperatura'):
        media = datos['temperatura'] == Compresor.Temperatura.MEDIA
        equipo.compresores_media, equipo.compresores_baja = int(media), int(not media)
    equipo.save()
    if tipo == Tipo.UNIDAD and 'temperatura' in datos:
        actual = equipo.detalles_compresores.order_by('numero').first()
        if datos['temperatura']:
            _aplicar_filas(equipo.detalles_compresores, [{
                'numero': actual.numero if actual else 1, 'temperatura': datos['temperatura'],
                'modelo': datos.get('compresor_modelo', ''), 'serie': datos.get('compresor_serie', '')}])
    elif tipo in FILAS and FILAS[tipo] in datos:
        relacion = equipo.detalles_compresores if tipo == Tipo.RACK else getattr(equipo, FILAS[tipo])
        _aplicar_filas(relacion, datos[FILAS[tipo]])
    return equipo
