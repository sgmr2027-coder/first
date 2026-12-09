"""Registro de equipos por cualquier usuario, con datos estandarizados y sin duplicados."""
from django import forms

from . import normalizacion as norm
from .models import Compresor, Marca, PlantaElectrica, Rack, Tienda, TipoEquipoMarca

MAX_COMPRESORES = 20
_MAYUS = {'class': 'form-control text-uppercase', 'autocomplete': 'off', 'spellcheck': 'false'}


def buscar_por_qr(id_qr, excluir=None):
    """Equipo (rack o planta) que ya usa ese código QR, sin importar mayúsculas/espacios."""
    k = norm.clave(id_qr)
    if not k:
        return None
    for modelo in (Rack, PlantaElectrica):
        qs = modelo.objects.select_related('tienda')
        if excluir is not None and isinstance(excluir, modelo):
            qs = qs.exclude(pk=excluir.pk)
        # Filtro rápido por coincidencia exacta y luego comparación por clave (AB-1 == ab 1).
        exacto = qs.filter(id_qr__iexact=norm.texto(id_qr)).first()
        if exacto:
            return exacto
        for equipo in qs.only('id_qr', 'tienda__nombre'):
            if norm.clave(equipo.id_qr) == k:
                return equipo
    return None


def _describir(equipo):
    tipo = 'Rack' if isinstance(equipo, Rack) else 'Planta'
    return f'{tipo} {equipo.id_qr} en {equipo.tienda.nombre}'


class EquipoBaseForm(forms.ModelForm):
    tipo = None  # 'rack' | 'planta'

    tienda = forms.ModelChoiceField(
        queryset=Tienda.objects.select_related('zona').order_by('nombre'),
        empty_label='— Seleccionar tienda —', widget=forms.Select(attrs={'class': 'form-select'}),
        error_messages={'required': 'Selecciona la tienda donde está el equipo.'},
    )
    marca = forms.ChoiceField(label='Marca', widget=forms.Select(attrs={'class': 'form-select'}),
                              error_messages={'required': 'Selecciona la marca.'})

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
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

    def clean_id_qr(self):
        valor = norm.texto(self.cleaned_data['id_qr'])
        if not valor:
            raise forms.ValidationError('Escribe el código del equipo.')
        existente = buscar_por_qr(valor)
        if existente:
            raise forms.ValidationError(f'Ese código ya está registrado: {_describir(existente)}.')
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
            k = norm.clave(serie)
            for otro in modelo_cls.objects.filter(marca=marca).exclude(serie='').select_related('tienda'):
                if norm.clave(otro.serie) == k:
                    self.add_error('serie', f'Ya existe un equipo {marca} con el serial {otro.serie}: {_describir(otro)}.')
                    break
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


def leer_compresores(data, media, baja):
    """Filas de compresores enviadas por el formulario (comp-N-modelo / comp-N-serie).
    Devuelve (lista de dicts, errores). Los seriales no se pueden repetir."""
    filas, errores, vistos = [], [], {}
    total = min((media or 0) + (baja or 0), 2 * MAX_COMPRESORES)
    existentes = None  # se cargan una sola vez, solo si hay seriales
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
                if existentes is None:
                    existentes = {norm.clave(c.serie): c for c in
                                  Compresor.objects.exclude(serie='').select_related('rack__tienda')}
                otro = existentes.get(k)
                if otro:
                    errores.append(f'El serial {serie} (C{n}) ya está registrado en el compresor C{otro.numero} '
                                   f'del rack {otro.rack.id_qr} ({otro.rack.tienda.nombre}).')
        filas.append({'numero': n, 'temperatura': temperatura, 'modelo': modelo, 'serie': serie})
    return filas, errores


class MarcaForm(forms.ModelForm):
    class Meta:
        model = Marca
        fields = ['nombre', 'tipo_equipo']
        widgets = {
            'nombre': forms.TextInput(attrs={**_MAYUS, 'placeholder': 'Ej: CARRIER'}),
            'tipo_equipo': forms.Select(attrs={'class': 'form-select'}),
        }
