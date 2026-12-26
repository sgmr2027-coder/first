"""Un formulario por tipo de equipo, con la definición de sus campos una sola vez: la usan el
técnico al proponer y la gestión al aprobar. No tienen código ni tienda, así que un POST no los
puede cambiar. `datos()` devuelve el diccionario de verificaciones.datos.
"""
from django import forms

from inventory import normalizacion as norm
from inventory.forms import CAMPOS_FILA, MAX_COMPRESORES, leer_compresores, leer_filas
from inventory.models import (
    MAX_FILAS, AireAcondicionado, CamaraFrigorifica, Compresor, EquipoFrio, Marca, Nevera, Rack, TipoEquipoMarca,
)

from .datos import FILAS, numero_texto
from .models import Estado, Tipo, Verificacion

_TEXTO = {'class': 'form-control', 'autocomplete': 'off'}
_MAYUS = {'class': 'form-control text-uppercase', 'autocomplete': 'off', 'spellcheck': 'false'}
_SELECT = {'class': 'form-select'}
_ELIGE = ('', '— Seleccionar —')


def _mayusculas(etiqueta, largo=100, **extra):
    return forms.CharField(label=etiqueta, max_length=largo, required=False,
                           widget=forms.TextInput(attrs={**_MAYUS, **extra}))


def _frase(etiqueta, largo, ejemplo=''):
    return forms.CharField(label=etiqueta, max_length=largo, required=False,
                           widget=forms.TextInput(attrs={**_TEXTO, 'placeholder': ejemplo}))


def _lista(etiqueta, opciones, requerido=True, **extra):
    return forms.ChoiceField(label=etiqueta, required=requerido, choices=[_ELIGE, *opciones],
                             widget=forms.Select(attrs=_SELECT), **extra)


def _decimal(etiqueta, cifras, requerido=False):
    return forms.DecimalField(label=etiqueta, max_digits=cifras, decimal_places=2, required=requerido,
                              widget=forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.01',
                                                              'inputmode': 'decimal'}))


def _entero(etiqueta, maximo, minimo=1, requerido=False):
    return forms.IntegerField(label=etiqueta, min_value=minimo, max_value=maximo, required=requerido,
                              widget=forms.NumberInput(attrs={'class': 'form-control', 'min': minimo,
                                                              'max': maximo, 'inputmode': 'numeric'}))


class EquipoForm(forms.Form):
    """Base: placa y ubicación. `estricto=False` sirve para guardar un borrador a medias."""
    tipo = ''
    CON_PLACA = True
    marca = _mayusculas('Marca', list='marcas')
    modelo = _mayusculas('Modelo')
    serie = _mayusculas('Serial')
    ubicacion = _frase('Ubicación', 200)
    ORDEN = ()

    def __init__(self, data=None, *, tienda, sin_placa=False, estricto=True, datos=None):
        self.tienda, self.sin_placa, self.estricto = tienda, sin_placa, estricto
        self.datos_iniciales = datos or {}
        super().__init__(data, initial=self._inicial(self.datos_iniciales))
        if not self.CON_PLACA:
            for nombre in ('marca', 'modelo', 'serie'):
                del self.fields[nombre]
        if self.ORDEN:
            self.order_fields(self.ORDEN)
        if self.CON_PLACA and not sin_placa:
            for nombre in ('marca', 'modelo', 'serie'):
                self.fields[nombre].required = True
        if not estricto:
            for campo in self.fields.values():
                campo.required = False
        self.filas = []

    def _inicial(self, datos):
        return {k: v for k, v in datos.items() if not isinstance(v, list)}

    def marcas(self):
        return Marca.para(self.tipo).values_list('nombre', flat=True)

    def clean_marca(self):
        return norm.texto(self.cleaned_data.get('marca'))

    def clean_modelo(self):
        return norm.texto(self.cleaned_data.get('modelo'))

    def clean_serie(self):
        return norm.texto(self.cleaned_data.get('serie'))

    def clean_ubicacion(self):
        return norm.frase(self.cleaned_data.get('ubicacion'))

    def clean_voltaje(self):
        return norm.frase(self.cleaned_data.get('voltaje'))

    def _positivos(self, datos, *campos):
        for campo in campos:
            if datos.get(campo) is not None and datos[campo] <= 0:
                self.add_error(campo, 'Debe ser mayor que 0.')

    def _valor(self, nombre):
        """El valor limpio; si no pasó la validación, lo escrito (para no perderlo en un borrador)."""
        campo = self.fields[nombre]
        if nombre not in self.cleaned_data:
            return str(self.data.get(nombre, '')).strip()
        valor = self.cleaned_data[nombre]
        if isinstance(campo, forms.DecimalField):
            return numero_texto(valor)
        return valor

    def datos(self):
        """Llamar después de is_valid()."""
        datos = {nombre: self._valor(nombre) for nombre in self.fields if nombre != 'cantidad'}
        if 'fases' in datos:
            fases = str(datos['fases'] or '')
            datos['fases'] = int(fases) if fases.isdecimal() else None
        return datos

    # Filas ------------------------------------------------------------------
    def filas_previas(self):
        """Para pintar las filas: lo enviado o, si no se ha enviado, lo guardado."""
        return []


class RackForm(EquipoForm):
    tipo = Tipo.RACK
    refigerante = _lista('Refrigerante', norm.REFRIGERANTE_CHOICES)
    compresores_media = _entero('Compresores de media temperatura', MAX_COMPRESORES, 0)
    compresores_baja = _entero('Compresores de baja temperatura', MAX_COMPRESORES, 0)

    def _leer_compresores(self):
        def cantidad(nombre):
            valor = str(self.data.get(nombre, '')).strip()
            return min(int(valor), MAX_COMPRESORES) if valor.isdecimal() else 0
        return leer_compresores(self.data, cantidad('compresores_media'), cantidad('compresores_baja'),
                                usuario=None, contra_inventario=False)

    def clean(self):
        datos = super().clean()
        if not (datos.get('compresores_media') or 0) + (datos.get('compresores_baja') or 0):
            self.add_error('compresores_media', 'Un rack debe tener al menos un compresor.')
        self.filas, errores = self._leer_compresores()
        if any(len(f['modelo']) > 100 or len(f['serie']) > 100 for f in self.filas):
            errores.append('El modelo y el serial de cada compresor admiten 100 caracteres.')
        if errores:
            self.add_error(None, errores)
        return datos

    def datos(self):
        datos = super().datos()
        datos['compresores'] = [{**f, 'temperatura': str(f['temperatura'])} for f in self.filas]
        return datos

    def filas_previas(self):
        if self.is_bound:
            return self._leer_compresores()[0]
        return [{'numero': n, 'modelo': f.get('modelo', ''), 'serie': f.get('serie', '')}
                for n, f in enumerate(self.datos_iniciales.get('compresores', []), 1)]


class UnidadForm(EquipoForm):
    """Unidad 1 a 1: unidad condensadora con un solo compresor."""
    tipo = Tipo.UNIDAD
    refigerante = _lista('Refrigerante', norm.REFRIGERANTE_CHOICES)
    temperatura = _lista('Temperatura de trabajo', Compresor.Temperatura.choices)
    compresor_modelo = _mayusculas('Modelo del compresor')
    compresor_serie = _mayusculas('Serial del compresor (opcional)')
    potencia_hp = _decimal('Potencia (HP)', 6)
    capacidad_btu = _entero('Capacidad (BTU/h)', 10_000_000)
    voltaje = _frase('Voltaje', 30, 'Ej: 208-230 V')
    fases = _lista('Fases', Rack.FASES, requerido=False)
    corriente_nominal = _decimal('Corriente nominal (A)', 7)
    corriente_maxima = _decimal('Corriente máxima (A)', 7)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['compresor_modelo'].required = self.estricto

    def clean_compresor_modelo(self):
        return norm.texto(self.cleaned_data.get('compresor_modelo'))

    def clean_compresor_serie(self):
        return norm.texto(self.cleaned_data.get('compresor_serie'))

    def clean(self):
        datos = super().clean()
        self._positivos(datos, 'potencia_hp', 'corriente_nominal', 'corriente_maxima')
        nominal, maxima = datos.get('corriente_nominal'), datos.get('corriente_maxima')
        if nominal is not None and maxima is not None and maxima < nominal:
            self.add_error('corriente_maxima', 'La corriente máxima no puede ser menor que la nominal.')
        return datos


class PlantaForm(EquipoForm):
    tipo = Tipo.PLANTA
    capacidad_kva = _decimal('Capacidad (kVA)', 8, requerido=True)

    def clean(self):
        datos = super().clean()
        self._positivos(datos, 'capacidad_kva')
        return datos


class AireForm(EquipoForm):
    tipo = Tipo.AIRE  # el campo «tipo» (mini split, cassette…) se agrega en __init__ por llamarse igual
    capacidad_btu = _entero('Capacidad (BTU/h)', 10_000_000)
    refigerante = _lista('Refrigerante', norm.REFRIGERANTE_CHOICES, requerido=False)
    voltaje = _frase('Voltaje', 30, 'Ej: 208-230 V')
    fases = _lista('Fases', Rack.FASES, requerido=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['tipo'] = _lista('Tipo de aire', AireAcondicionado.Tipo.choices, requerido=self.estricto)
        self.order_fields(['tipo'])
        self.fields['ubicacion'].required = self.estricto


class TrampaForm(EquipoForm):
    """Trampa de grasa: no tiene placa ni marca."""
    tipo = Tipo.TRAMPA
    CON_PLACA = False
    capacidad_litros = _entero('Capacidad en litros (opcional)', 1_000_000)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['ubicacion'].required = self.estricto


class SelectConexion(forms.Select):
    """Cada rack lleva su clase para filtrar la lista en el navegador."""
    clases = {}

    def create_option(self, name, value, *args, **kwargs):
        opcion = super().create_option(name, value, *args, **kwargs)
        if value in self.clases:
            opcion['attrs']['data-clase'] = self.clases[value]
        return opcion


class FrioForm(EquipoForm):
    """Base de neveras y cámaras: conexión, defrost y filas de módulos o evaporadores."""
    prefijo_fila = nombre_fila = ''
    conexion = _lista('Conexión', EquipoFrio.Conexion.choices)
    rack = forms.ChoiceField(label='Rack o unidad 1 a 1', required=False, choices=[_ELIGE],
                             widget=SelectConexion(attrs=_SELECT),
                             error_messages={'invalid_choice': 'Ese equipo no está disponible.'})
    defrost = _lista('Defrost', EquipoFrio.Defrost.choices)
    cantidad = _entero('Cantidad', MAX_FILAS, requerido=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        opciones, clases, self._racks = [_ELIGE], {}, {}
        for rack in Rack.objects.filter(tienda=self.tienda, activo=True).order_by('id_qr'):
            clave = f'r{rack.pk}'
            opciones.append((clave, f'{rack.id_qr} · {rack.nombre_tipo}'))
            clases[clave], self._racks[clave] = rack.clase, rack.id_qr
        # Los racks y unidades que se están proponiendo en la misma tienda.
        propuestos = Verificacion.objects.filter(
            tienda=self.tienda, tipo__in=(Tipo.RACK, Tipo.UNIDAD), equipo_id__isnull=True,
        ).exclude(estado=Estado.APROBADA).order_by('codigo')
        for v in propuestos:
            clave = f'v{v.pk}'
            opciones.append((clave, f'{v.codigo} · {v.get_tipo_display()} (propuesto)'))
            clases[clave], self._racks[clave] = v.tipo, v.codigo
        campo = self.fields['rack']
        campo.choices = opciones
        campo.widget.clases = clases
        self.fields['cantidad'].label = f'Cantidad de {self.CANTIDAD_DE}'

    def _inicial(self, datos):
        inicial = super()._inicial(datos)
        if datos.get('rack_propuesto'):
            aprobado = Verificacion.objects.filter(pk=datos['rack_propuesto'], estado=Estado.APROBADA).first()
            inicial['rack'] = f'r{aprobado.equipo_id}' if aprobado else f"v{datos['rack_propuesto']}"
        elif datos.get('rack'):
            rack = str(datos['rack'])
            inicial['rack'] = f'r{rack}' if rack.isdecimal() else rack
        inicial['cantidad'] = len(datos.get(FILAS[self.tipo], [])) or None
        return inicial

    def clean(self):
        datos = super().clean()
        conexion = datos.get('conexion')
        if conexion in (EquipoFrio.Conexion.RACK, EquipoFrio.Conexion.UNIDAD):
            cual = 'la unidad 1 a 1' if conexion == EquipoFrio.Conexion.UNIDAD else 'el rack'
            elegido = datos.get('rack')
            if 'rack' not in self.errors and (
                    not elegido or self.fields['rack'].widget.clases.get(elegido) != conexion):
                self.add_error('rack', f'Elige {cual} al que está conectada.')
        self.filas, errores = leer_filas(self.data, datos.get('cantidad'), self.prefijo_fila, self.nombre_fila)
        if errores:
            self.add_error(None, errores)
        return datos

    def _filas_escritas(self):
        cantidad = str(self.data.get('cantidad', '')).strip()
        total = min(int(cantidad), MAX_FILAS) if cantidad.isdecimal() else 0
        return [{'numero': n, **{c: norm.frase(self.data.get(f'{self.prefijo_fila}-{n}-{c}'))[:30]
                                 for c in CAMPOS_FILA}}
                for n in range(1, total + 1)]

    def datos(self):
        datos = super().datos()
        elegido = datos.pop('rack', '') or ''
        if datos.get('conexion') not in (EquipoFrio.Conexion.RACK, EquipoFrio.Conexion.UNIDAD):
            elegido = ''
        datos['rack'] = int(elegido[1:]) if elegido.startswith('r') else None
        datos['rack_propuesto'] = int(elegido[1:]) if elegido.startswith('v') else None
        datos['rack_codigo'] = self._racks.get(elegido, '')
        completas = self.filas and all(f['medida_m'] is not None and f['motores'] is not None for f in self.filas)
        if completas and not self.non_field_errors():
            filas = [{**f, 'medida_m': numero_texto(f['medida_m']), 'vatiaje': numero_texto(f['vatiaje'])}
                     for f in self.filas]
        else:  # borrador a medias: se guarda lo escrito
            filas = self._filas_escritas()
        datos[FILAS[self.tipo]] = filas
        return datos

    def filas_previas(self):
        if self.is_bound:
            return self._filas_escritas()
        return [{'numero': n, **{c: '' if f.get(c) is None else str(f.get(c)) for c in CAMPOS_FILA}}
                for n, f in enumerate(self.datos_iniciales.get(FILAS[self.tipo], []), 1)]


class NeveraForm(FrioForm):
    tipo = Tipo.NEVERA
    prefijo_fila, nombre_fila, CANTIDAD_DE = 'modulo', 'Módulo', 'módulos'
    forma = _lista('Forma', Nevera.Forma.choices)
    forma_otra = forms.CharField(label='¿Cuál forma?', max_length=60, required=False,
                                 widget=forms.TextInput(attrs={**_TEXTO, 'list': 'formas-usadas'}))
    compresor_marca = _mayusculas('Marca del compresor')
    compresor_modelo = _mayusculas('Modelo del compresor')
    compresor_rla = _decimal('RLA del compresor (A)', 7)
    compresor_lra = _decimal('LRA del compresor (A)', 7)
    compresor_voltaje = _frase('Voltaje del compresor', 30, 'Ej: 115 V')
    ORDEN = ('marca', 'modelo', 'serie', 'ubicacion', 'forma', 'forma_otra', 'conexion', 'rack', 'defrost',
             *Nevera.CAMPOS_COMPRESOR, 'cantidad')

    def formas_usadas(self):
        return (Nevera.objects.exclude(forma_otra='').order_by('forma_otra')
                .values_list('forma_otra', flat=True).distinct())

    def marcas(self):
        return Marca.para(TipoEquipoMarca.FRIO).values_list('nombre', flat=True)

    def campos_compresor(self):
        return [self[nombre] for nombre in Nevera.CAMPOS_COMPRESOR]

    def clean_forma_otra(self):
        return norm.oracion(self.cleaned_data.get('forma_otra'))

    def clean_compresor_marca(self):
        return norm.texto(self.cleaned_data.get('compresor_marca'))

    def clean_compresor_modelo(self):
        return norm.texto(self.cleaned_data.get('compresor_modelo'))

    def clean_compresor_voltaje(self):
        return norm.frase(self.cleaned_data.get('compresor_voltaje'))

    def clean(self):
        datos = super().clean()
        if datos.get('forma') == Nevera.Forma.OTRA and not datos.get('forma_otra') and self.estricto:
            self.add_error('forma_otra', 'Escribe cuál es la forma.')
        if datos.get('conexion') == EquipoFrio.Conexion.AUTOCONTENIDA:
            for campo in Nevera.CAMPOS_COMPRESOR:
                if self.estricto and campo not in self.errors and datos.get(campo) in (None, ''):
                    self.add_error(campo, 'Es obligatorio en las neveras autocontenidas.')
            self._positivos(datos, 'compresor_rla', 'compresor_lra')
        return datos

    def datos(self):
        datos = super().datos()
        if datos.get('forma') != Nevera.Forma.OTRA:
            datos['forma_otra'] = ''
        if datos.get('conexion') != EquipoFrio.Conexion.AUTOCONTENIDA:
            for campo in Nevera.CAMPOS_COMPRESOR:
                datos[campo] = None if campo in ('compresor_rla', 'compresor_lra') else ''
        return datos


class CamaraForm(FrioForm):
    tipo = Tipo.CAMARA
    prefijo_fila, nombre_fila, CANTIDAD_DE = 'evaporador', 'Evaporador', 'evaporadores'
    temperatura = _lista('Conservación o congelación', CamaraFrigorifica.Temperatura.choices)
    ORDEN = ('marca', 'modelo', 'serie', 'ubicacion', 'temperatura', 'conexion', 'rack', 'defrost', 'cantidad')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['conexion'].choices = [_ELIGE] + [
            c for c in EquipoFrio.Conexion.choices if c[0] != EquipoFrio.Conexion.AUTOCONTENIDA]

    def marcas(self):
        return Marca.para(TipoEquipoMarca.FRIO).values_list('nombre', flat=True)


FORMULARIOS = {f.tipo: f for f in (
    RackForm, UnidadForm, PlantaForm, AireForm, TrampaForm, NeveraForm, CamaraForm)}


def formulario_de(tipo):
    return FORMULARIOS[tipo]


def resumen(tipo, tienda, datos):
    """[(etiqueta, valor)] para mostrar los datos en pantalla."""
    if not datos:
        return []
    form = formulario_de(tipo)(tienda=tienda, datos=datos, estricto=False)
    lineas = []
    for nombre, campo in form.fields.items():
        if nombre == 'cantidad':
            continue
        valor = datos.get('rack_codigo') if nombre == 'rack' else datos.get(nombre)
        if valor not in (None, '') and nombre != 'rack' and isinstance(campo, forms.ChoiceField):
            valor = dict((str(k), v) for k, v in campo.choices).get(str(valor), valor)
        if valor in (None, ''):
            if nombre not in ('marca', 'modelo', 'serie', 'ubicacion'):
                continue
            valor = '—'
        lineas.append((campo.label, valor))
    for fila in datos.get('compresores', []):
        temperatura = dict(Compresor.Temperatura.choices).get(fila.get('temperatura'), '')
        lineas.append((f"Compresor {fila['numero']}", ' · '.join(
            str(v) for v in (temperatura, fila.get('modelo'), fila.get('serie')) if v)))
    for clave, nombre in (('modulos', 'Módulo'), ('evaporadores', 'Evaporador')):
        for fila in datos.get(clave, []):
            partes = [f"{fila.get('medida_m') or '—'} m", f"motores: {fila.get('motores')}"]
            if fila.get('vatiaje'):
                partes.append(f"{fila['vatiaje']} W")
            if fila.get('voltaje'):
                partes.append(str(fila['voltaje']))
            lineas.append((f"{nombre} {fila['numero']}", ' · '.join(partes)))
    return lineas
