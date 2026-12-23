"""Registro de equipos por cualquier usuario, con datos estandarizados y sin duplicados."""
from django import forms

from servicios.models import TrampaGrasa
from users.zonas import limitar_a_zonas, zona_visible

from . import normalizacion as norm
from .models import (
    SIN_AIRES, AireAcondicionado, Compresor, Marca, PlantaElectrica, Rack, Tienda, TipoEquipoMarca,
)

MAX_COMPRESORES = 20
_MAYUS = {'class': 'form-control text-uppercase', 'autocomplete': 'off', 'spellcheck': 'false'}


def buscar_por_qr(id_qr, excluir=None):
    """Equipo (de cualquier tipo) que ya usa ese código QR, sin importar mayúsculas/espacios."""
    k = norm.clave(id_qr)
    if not k:
        return None
    for modelo in (Rack, PlantaElectrica, AireAcondicionado, TrampaGrasa):
        qs = modelo.objects.select_related('tienda').filter(clave_qr=k)  # búsqueda indexada (AB-1 == ab 1)
        if excluir is not None and isinstance(excluir, modelo):
            qs = qs.exclude(pk=excluir.pk)
        equipo = qs.first()
        if equipo:
            return equipo
    return None


def describir_tipo(equipo):
    """'Rack', 'Unidad 1 a 1', 'Planta', 'Aire acondicionado' o 'Trampa de grasa'."""
    return equipo.nombre_tipo


# Lo único que se le dice a un coordinador sobre un equipo de una zona que no ve.
EN_OTRA_ZONA = 'ya está registrado en otra zona'


def _describir(equipo):
    tipo = describir_tipo(equipo)
    return f'{tipo} {equipo.id_qr} en {equipo.tienda.nombre}'


def _duplicado(usuario, equipo, asunto, detalle):
    """Mensaje de duplicado: sin datos de la tienda si es de una zona que no ve."""
    if not zona_visible(usuario, equipo.tienda.zona_id):
        return f'{asunto} {EN_OTRA_ZONA}.'
    return detalle


class EquipoBaseForm(forms.ModelForm):
    tipo = None  # 'rack' | 'unidad' | 'planta' | 'aire'
    CAMPOS_UBICACION = ('tienda', 'id_qr', 'ubicacion')
    CAMPOS_COMPRESOR = ()  # se muestran aparte, en la sección de compresores

    tienda = forms.ModelChoiceField(
        queryset=Tienda.objects.select_related('zona').order_by('nombre'),
        empty_label='— Seleccionar tienda —', widget=forms.Select(attrs={'class': 'form-select'}),
        error_messages={'required': 'Selecciona la tienda donde está el equipo.'},
    )
    marca = forms.ChoiceField(label='Marca', widget=forms.Select(attrs={'class': 'form-select'}),
                              error_messages={'required': 'Selecciona la marca.'})

    def __init__(self, *args, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario
        self.fields['tienda'].queryset = limitar_a_zonas(self.fields['tienda'].queryset, usuario, 'zona_id')
        self.fields['marca'].choices = [('', '— Seleccionar marca —')] + [
            (m.nombre, m.nombre) for m in Marca.para(self.tipo)
        ]
        self.fields['id_qr'].label = 'Código QR / ID del equipo'
        self.fields['id_qr'].help_text = 'Tal como aparece en la etiqueta. Se guarda en MAYÚSCULAS.'
        self.fields['modelo'].required = True
        self.fields['ubicacion'].widget.attrs.update({'class': 'form-control'})
        self.fields['ubicacion'].help_text = ''
        for campo in ('id_qr', 'modelo', 'serie'):
            self.fields[campo].widget.attrs.update(_MAYUS)

    def campos_tecnicos(self):
        aparte = self.CAMPOS_UBICACION + self.CAMPOS_COMPRESOR
        return [self[nombre] for nombre in self.fields if nombre not in aparte]

    def campos_compresor(self):
        return [self[nombre] for nombre in self.CAMPOS_COMPRESOR]

    def clean_id_qr(self):
        valor = norm.texto(self.cleaned_data['id_qr'])
        if not valor:
            raise forms.ValidationError('Escribe el código del equipo.')
        existente = buscar_por_qr(valor)
        if existente:
            raise forms.ValidationError(_duplicado(
                self.usuario, existente, 'Ese código',
                f'Ese código ya está registrado: {_describir(existente)}.'))
        return valor

    def clean_modelo(self):
        return norm.texto(self.cleaned_data['modelo'])

    def clean_serie(self):
        return norm.texto(self.cleaned_data.get('serie'))

    def clean_ubicacion(self):
        return norm.frase(self.cleaned_data.get('ubicacion'))

    def clean(self):
        datos = super().clean()
        marca, serie = datos.get('marca'), datos.get('serie')
        modelo_cls = self._meta.model
        # Mismo serial de la misma marca = mismo equipo.
        if marca and serie:
            otro = (modelo_cls.objects.filter(marca=marca, clave_serie=norm.clave(serie))
                    .select_related('tienda').first())
            if otro:
                self.add_error('serie', _duplicado(
                    self.usuario, otro, 'Ese serial',
                    f'Ya existe un equipo {marca} con el serial {otro.serie}: {_describir(otro)}.'))
        # Sin serial: misma tienda + marca + modelo + ubicación se considera duplicado.
        tienda, modelo = datos.get('tienda'), datos.get('modelo')
        if tienda and marca and modelo and not serie:
            ubic = norm.clave(datos.get('ubicacion'))
            for otro in modelo_cls.objects.filter(tienda=tienda, marca=marca, modelo=modelo):
                if norm.clave(otro.ubicacion) == ubic:
                    raise forms.ValidationError(
                        f'Parece un equipo ya registrado ({_describir(otro)}, mismo modelo y ubicación). '
                        'Si es otro equipo, indica su serial o una ubicación distinta.')
        return datos


class RackForm(EquipoBaseForm):
    tipo = TipoEquipoMarca.RACK
    CAMPOS_COMPRESOR = ('compresores_media', 'compresores_baja')

    class Meta:
        model = Rack
        fields = ['tienda', 'id_qr', 'marca', 'modelo', 'serie', 'refigerante', 'ubicacion',
                  'compresores_media', 'compresores_baja']
        labels = {'refigerante': 'Refrigerante', 'serie': 'Serial (opcional)', 'ubicacion': 'Ubicación',
                  'compresores_media': 'Compresores de media temperatura',
                  'compresores_baja': 'Compresores de baja temperatura'}
        widgets = {
            'refigerante': forms.Select(attrs={'class': 'form-select'}),
            'compresores_media': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'max': MAX_COMPRESORES}),
            'compresores_baja': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'max': MAX_COMPRESORES}),
            'ubicacion': forms.TextInput(attrs={'placeholder': 'Ej: Cuarto de máquinas, terraza'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['refigerante'].required = True
        self.fields['refigerante'].choices = [('', '— Seleccionar refrigerante —')] + norm.REFRIGERANTE_CHOICES
        self.fields['refigerante'].error_messages['required'] = 'Selecciona el refrigerante.'

    def clean(self):
        datos = super().clean()
        media, baja = datos.get('compresores_media') or 0, datos.get('compresores_baja') or 0
        if media + baja == 0:
            self.add_error('compresores_media', 'Un rack debe tener al menos un compresor.')
        if media > MAX_COMPRESORES or baja > MAX_COMPRESORES:
            raise forms.ValidationError(f'Máximo {MAX_COMPRESORES} compresores por temperatura.')
        return datos


class UnidadForm(EquipoBaseForm):
    """Unidad 1 a 1: unidad condensadora con un solo compresor."""
    tipo = 'unidad'
    CAMPOS_COMPRESOR = ('temperatura', 'compresor_modelo', 'compresor_serie')

    temperatura = forms.ChoiceField(
        label='Temperatura de trabajo',
        choices=[('', '— Seleccionar —')] + Compresor.Temperatura.choices,
        widget=forms.Select(attrs={'class': 'form-select'}),
        error_messages={'required': 'Selecciona la temperatura de trabajo.'},
    )
    compresor_modelo = forms.CharField(
        label='Modelo del compresor', max_length=100, widget=forms.TextInput(attrs=dict(_MAYUS)),
        error_messages={'required': 'Escribe el modelo del compresor.'},
    )
    compresor_serie = forms.CharField(
        label='Serial del compresor (opcional)', max_length=100, required=False,
        widget=forms.TextInput(attrs=dict(_MAYUS)),
    )

    class Meta:
        model = Rack
        fields = ['tienda', 'id_qr', 'marca', 'modelo', 'serie', 'refigerante', 'ubicacion', 'potencia_hp',
                  'capacidad_btu', 'voltaje', 'fases', 'corriente_nominal', 'corriente_maxima']
        labels = {'refigerante': 'Refrigerante', 'serie': 'Serial (opcional)', 'ubicacion': 'Ubicación',
                  'fases': 'Fases'}
        widgets = {
            'refigerante': forms.Select(attrs={'class': 'form-select'}),
            'ubicacion': forms.TextInput(attrs={'placeholder': 'Ej: Cuarto de máquinas, terraza'}),
            'potencia_hp': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.01'}),
            'capacidad_btu': forms.NumberInput(attrs={'class': 'form-control', 'min': 1}),
            'voltaje': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ej: 208-230 V'}),
            'fases': forms.Select(attrs={'class': 'form-select'}),
            'corriente_nominal': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.01'}),
            'corriente_maxima': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.01'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.clase = Rack.Clase.UNIDAD
        self.instance.compresores_media = 1  # se ajusta en clean() según la temperatura
        self.fields['refigerante'].required = True
        self.fields['refigerante'].choices = [('', '— Seleccionar refrigerante —')] + norm.REFRIGERANTE_CHOICES
        self.fields['refigerante'].error_messages['required'] = 'Selecciona el refrigerante.'
        self.fields['fases'].choices = [('', '— Seleccionar —')] + Rack.FASES
        self.compresores = []

    def clean(self):
        datos = super().clean()
        for campo in ('potencia_hp', 'capacidad_btu', 'corriente_nominal', 'corriente_maxima'):
            if datos.get(campo) is not None and datos[campo] <= 0:
                self.add_error(campo, 'Debe ser mayor que 0.')
        nominal, maxima = datos.get('corriente_nominal'), datos.get('corriente_maxima')
        if nominal is not None and maxima is not None and maxima < nominal:
            self.add_error('corriente_maxima', 'La corriente máxima no puede ser menor que la nominal.')
        temperatura = datos.get('temperatura')
        if temperatura:
            media = 1 if temperatura == Compresor.Temperatura.MEDIA else 0
            self.instance.compresores_media, self.instance.compresores_baja = media, 1 - media
            self.compresores, errores = leer_compresores(
                {'comp-1-modelo': datos.get('compresor_modelo'), 'comp-1-serie': datos.get('compresor_serie')},
                media, 1 - media, usuario=self.usuario,
            )
            for error in errores:
                self.add_error('compresor_serie', error)
        return datos


class PlantaForm(EquipoBaseForm):
    tipo = TipoEquipoMarca.PLANTA

    class Meta:
        model = PlantaElectrica
        fields = ['tienda', 'id_qr', 'marca', 'modelo', 'serie', 'capacidad_kva', 'ubicacion']
        labels = {'serie': 'Serial', 'capacidad_kva': 'Capacidad (kVA)', 'ubicacion': 'Ubicación'}
        widgets = {
            'capacidad_kva': forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'step': '0.01'}),
            'ubicacion': forms.TextInput(attrs={'placeholder': 'Ej: Patio trasero, cuarto de planta'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['serie'].required = True
        self.fields['capacidad_kva'].required = True
        self.fields['serie'].error_messages['required'] = 'El serial es obligatorio en plantas eléctricas.'

    def clean_capacidad_kva(self):
        valor = self.cleaned_data['capacidad_kva']
        if valor is not None and valor <= 0:
            raise forms.ValidationError('La capacidad debe ser mayor que 0.')
        return valor


class AireForm(EquipoBaseForm):
    """Aire acondicionado: solo tipo y ubicación son obligatorios; la placa puede faltar."""
    tipo = TipoEquipoMarca.AIRE

    class Meta:
        model = AireAcondicionado
        fields = ['tienda', 'id_qr', 'tipo', 'marca', 'modelo', 'serie', 'capacidad_btu', 'refigerante',
                  'voltaje', 'fases', 'ubicacion']
        labels = {'tipo': 'Tipo de aire', 'refigerante': 'Refrigerante', 'serie': 'Serial', 'fases': 'Fases',
                  'ubicacion': 'Ubicación'}
        widgets = {
            'tipo': forms.Select(attrs={'class': 'form-select'}),
            'refigerante': forms.Select(attrs={'class': 'form-select'}),
            'capacidad_btu': forms.NumberInput(attrs={'class': 'form-control', 'min': 1}),
            'voltaje': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ej: 208-230 V'}),
            'fases': forms.Select(attrs={'class': 'form-select'}),
            'ubicacion': forms.TextInput(attrs={'placeholder': 'Ej: Oficina, zona de cajas'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Solo tiendas de zonas con aires activos.
        self.fields['tienda'].queryset = self.fields['tienda'].queryset.filter(zona__aires_activo=True)
        self.fields['tienda'].error_messages['invalid_choice'] = SIN_AIRES
        self.fields['marca'].required = False
        self.fields['modelo'].required = False
        self.fields['tipo'].choices = [('', '— Seleccionar tipo —')] + AireAcondicionado.Tipo.choices
        self.fields['refigerante'].choices = [('', '— Seleccionar refrigerante —')] + norm.REFRIGERANTE_CHOICES
        self.fields['fases'].choices = [('', '— Seleccionar —')] + Rack.FASES

    def clean_capacidad_btu(self):
        valor = self.cleaned_data['capacidad_btu']
        if valor is not None and valor <= 0:
            raise forms.ValidationError('La capacidad debe ser mayor que 0.')
        return valor


def leer_compresores(data, media, baja, usuario):
    """Filas de compresores enviadas por el formulario (comp-N-modelo / comp-N-serie).
    Devuelve (lista de dicts, errores). Los seriales no se pueden repetir."""
    filas, errores, vistos = [], [], {}
    total = min((media or 0) + (baja or 0), 2 * MAX_COMPRESORES)
    for n in range(1, total + 1):
        modelo = norm.texto(data.get(f'comp-{n}-modelo'))
        serie = norm.texto(data.get(f'comp-{n}-serie'))
        temperatura = Compresor.Temperatura.MEDIA if n <= (media or 0) else Compresor.Temperatura.BAJA
        if serie:
            k = norm.clave(serie)
            if k in vistos:
                errores.append(f'El serial {serie} está repetido en los compresores C{vistos[k]} y C{n}.')
            else:
                vistos[k] = n
                otro = Compresor.objects.filter(clave_serie=k).select_related('rack__tienda').first()
                if otro:
                    dueno = 'de la unidad 1 a 1' if otro.rack.es_unidad else 'del rack'
                    errores.append(_duplicado(
                        usuario, otro.rack, f'El serial {serie} (C{n})',
                        f'El serial {serie} (C{n}) ya está registrado en el compresor C{otro.numero} '
                        f'{dueno} {otro.rack.id_qr} ({otro.rack.tienda.nombre}).'))
        filas.append({'numero': n, 'temperatura': temperatura, 'modelo': modelo, 'serie': serie})
    return filas, errores


class MarcaForm(forms.ModelForm):
    class Meta:
        model = Marca
        fields = ['nombre', 'tipo_equipo', 'para_aires']
        widgets = {
            'nombre': forms.TextInput(attrs={**_MAYUS, 'placeholder': 'Ej: CARRIER'}),
            'tipo_equipo': forms.Select(attrs={'class': 'form-select'}),
            'para_aires': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }
