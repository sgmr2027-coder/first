"""Formularios de los servicios: registro de trampas, programación, empresas e informe."""
from django import forms
from django.contrib.auth import get_user_model
from django.utils import timezone

from inventory import normalizacion as norm
from inventory.models import Rack, Tienda
from operations.forms import _Medida
from planning.forms import FECHA_WIDGET, TecnicoField
from planning.models import Frecuencia
from users.zonas import limitar_a_zonas

from .models import EmpresaContratista, TipoServicio, TrampaGrasa

_TEXTO = {'class': 'form-control'}
_SELECT = {'class': 'form-select'}


def equipos_de(tipo, tienda):
    """Equipos activos de la tienda a los que se les puede hacer ese servicio."""
    modelo = Rack if tipo == TipoServicio.ACEITE else TrampaGrasa
    return modelo.objects.filter(activo=True, tienda=tienda).select_related('tienda').order_by('id_qr')


class TrampaForm(forms.ModelForm):
    """Registro de una trampa de grasa (se usa en la pantalla de registrar equipo)."""
    tienda = forms.ModelChoiceField(
        queryset=Tienda.objects.order_by('nombre'), empty_label='— Seleccionar tienda —',
        widget=forms.Select(attrs=_SELECT),
        error_messages={'required': 'Selecciona la tienda donde está el equipo.'},
    )

    class Meta:
        model = TrampaGrasa
        fields = ['tienda', 'id_qr', 'ubicacion', 'capacidad_litros']
        labels = {'id_qr': 'Código QR / ID del equipo', 'ubicacion': 'Ubicación',
                  'capacidad_litros': 'Capacidad en litros (opcional)'}
        widgets = {
            'id_qr': forms.TextInput(attrs={'class': 'form-control text-uppercase', 'autocomplete': 'off',
                                            'spellcheck': 'false'}),
            'ubicacion': forms.TextInput(attrs={**_TEXTO, 'placeholder': 'Ej: Panadería, cocina, carnes'}),
            'capacidad_litros': forms.NumberInput(attrs={**_TEXTO, 'min': 1}),
        }

    def __init__(self, *args, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario
        self.fields['tienda'].queryset = limitar_a_zonas(self.fields['tienda'].queryset, usuario, 'zona_id')
        self.fields['id_qr'].help_text = 'Tal como aparece en la etiqueta. Se guarda en MAYÚSCULAS.'
        self.fields['ubicacion'].help_text = ''

    def campos_tecnicos(self):
        return [self['capacidad_litros']]

    def campos_compresor(self):
        return []

    def clean_id_qr(self):
        from inventory.forms import EN_OTRA_ZONA, buscar_por_qr, describir_tipo  # evita el ciclo de importación
        from users.zonas import zona_visible
        valor = norm.texto(self.cleaned_data['id_qr'])
        if not valor:
            raise forms.ValidationError('Escribe el código del equipo.')
        existente = buscar_por_qr(valor)
        if existente:
            if not zona_visible(self.usuario, existente.tienda.zona_id):
                raise forms.ValidationError(f'Ese código {EN_OTRA_ZONA}.')
            raise forms.ValidationError(f'Ese código ya está registrado: {describir_tipo(existente)} '
                                        f'{existente.id_qr} en {existente.tienda.nombre}.')
        return valor

    def clean_capacidad_litros(self):
        valor = self.cleaned_data.get('capacidad_litros')
        if valor is not None and valor <= 0:
            raise forms.ValidationError('La capacidad debe ser mayor que 0.')
        return valor


class EmpresaForm(forms.ModelForm):
    class Meta:
        model = EmpresaContratista
        fields = ['nombre', 'nit', 'telefono', 'activo', 'reporta_en_sigma']
        widgets = {
            'nombre': forms.TextInput(attrs=_TEXTO), 'nit': forms.TextInput(attrs=_TEXTO),
            'telefono': forms.TextInput(attrs={**_TEXTO, 'inputmode': 'tel'}),
            'activo': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'reporta_en_sigma': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class ProgramarForm(forms.Form):
    """Programar (o editar el plan de) un servicio en una tienda."""
    equipos = forms.ModelMultipleChoiceField(
        queryset=TrampaGrasa.objects.none(), widget=forms.CheckboxSelectMultiple,
        error_messages={'required': 'Elige al menos un equipo.'},
    )
    fecha = forms.DateField(label='Fecha', widget=FECHA_WIDGET)
    frecuencia = forms.ChoiceField(label='Frecuencia', required=False, widget=forms.Select(attrs=_SELECT),
                                   choices=[('', 'Una sola vez')] + Frecuencia.choices)
    tolerancia_dias = forms.IntegerField(label='Tolerancia (días)', min_value=0, max_value=60, initial=3,
                                         widget=forms.NumberInput(attrs=_TEXTO))
    asignar_a = forms.ChoiceField(label='Asignar a', widget=forms.RadioSelect,
                                  choices=[('empresa', 'Contratista'), ('tecnico', 'Técnico')],
                                  initial='empresa')
    empresa = forms.ModelChoiceField(
        label='Empresa contratista', required=False, queryset=EmpresaContratista.objects.filter(activo=True),
        empty_label='— Seleccionar empresa —', widget=forms.Select(attrs=_SELECT))
    tecnico = TecnicoField(label='Técnico', required=False)

    def __init__(self, *args, usuario, tipo, tienda, plan=None, **kwargs):
        if plan is not None:
            rel = plan.racks if tipo == TipoServicio.ACEITE else plan.trampas
            kwargs.setdefault('initial', {
                'equipos': list(rel.values_list('pk', flat=True)), 'fecha': plan.fecha_inicio,
                'frecuencia': plan.frecuencia, 'tolerancia_dias': plan.tolerancia_dias,
                'asignar_a': 'empresa' if plan.empresa_id else 'tecnico',
                'empresa': plan.empresa_id, 'tecnico': plan.tecnico_id,
            })
        super().__init__(*args, **kwargs)
        self.plan = plan
        equipos = self.fields['equipos']
        equipos.queryset = equipos_de(tipo, tienda)
        equipos.label = 'Racks y unidades 1 a 1' if tipo == TipoServicio.ACEITE else 'Trampas de grasa'
        equipos.label_from_instance = lambda e: ' · '.join(filter(None, [
            e.id_qr, e.nombre_tipo, e.ubicacion,
            f'{e.total_compresores} compresor(es)' if tipo == TipoServicio.ACEITE else '']))
        if plan is None:
            equipos.initial = [e.pk for e in equipos.queryset]  # todos marcados
        else:
            self.fields['frecuencia'].choices = Frecuencia.choices
            self.fields['frecuencia'].required = True
            self.fields['fecha'].label = 'Fecha de inicio'
        self.fields['tecnico'].agrupar(usuario, tienda.zona)

    def clean_fecha(self):
        fecha = self.cleaned_data['fecha']
        sin_cambio = self.plan is not None and fecha == self.plan.fecha_inicio
        if fecha < timezone.localdate() and not sin_cambio:
            raise forms.ValidationError('No se puede programar en una fecha pasada.')
        return fecha

    def clean(self):
        datos = super().clean()
        campo = datos.get('asignar_a')
        if campo == 'empresa':
            datos['tecnico'] = None
            if not datos.get('empresa'):
                self.add_error('empresa', 'Elige la empresa contratista.')
        elif campo == 'tecnico':
            datos['empresa'] = None
            if not datos.get('tecnico'):
                self.add_error('tecnico', 'Elige el técnico.')
        return datos


class ReasignarForm(forms.Form):
    """El responsable va en un solo selector: 'e:ID' (empresa) o 't:ID' (técnico)."""
    responsable = forms.ChoiceField(label='Nuevo responsable', widget=forms.Select(attrs=_SELECT))
    motivo = forms.CharField(label='Motivo del cambio', required=False, max_length=200,
                             widget=forms.TextInput(attrs=_TEXTO))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['responsable'].choices = [('', '— Seleccionar —')] + opciones_responsable()

    def clean_responsable(self):
        clase, pk = self.cleaned_data['responsable'].split(':')
        if clase == 'e':
            return {'empresa': EmpresaContratista.objects.get(pk=pk), 'tecnico': None}
        return {'empresa': None, 'tecnico': get_user_model().objects.get(pk=pk)}


def opciones_responsable():
    """Empresas activas y técnicos activos, para selectores y filtros."""
    from users.models import Rol
    empresas = [(f'e:{e.pk}', e.nombre) for e in EmpresaContratista.objects.filter(activo=True)]
    tecnicos = sorted(get_user_model().objects.filter(rol=Rol.TECNICO, activo=True),
                      key=lambda u: u.nombre_visible.lower())
    return [('Contratistas', empresas), ('Técnicos', [(f't:{u.pk}', u.nombre_visible) for u in tecnicos])]


class MarcarHechoForm(forms.Form):
    """Cierre de un trabajo cuyo contratista reporta en su propia aplicación."""
    fecha_realizada = forms.DateField(label='Fecha de realización', widget=FECHA_WIDGET)
    numero_reporte = forms.CharField(label='Número de reporte o ticket del contratista (opcional)', required=False,
                                     max_length=60, widget=forms.TextInput(attrs=_TEXTO))
    nota = forms.CharField(label='Nota (opcional)', required=False, max_length=500,
                           widget=forms.Textarea(attrs={**_TEXTO, 'rows': 2}))

    def clean_fecha_realizada(self):
        fecha = self.cleaned_data['fecha_realizada']
        if fecha > timezone.localdate():
            raise forms.ValidationError('La fecha de realización no puede ser futura.')
        return fecha


# ─────────────────────────────────────────────────────────────────────────────
# Informe
# ─────────────────────────────────────────────────────────────────────────────

SI_NO = [('si', 'Sí'), ('no', 'No')]
SI_NO_NA = SI_NO + [('na', 'No aplica')]
ESTADO_RETIRADO = [('claro', 'Claro'), ('oscuro', 'Oscuro'), ('quemado', 'Quemado'), ('particulas', 'Con partículas')]
ACIDEZ = [('negativa', 'Negativa'), ('positiva', 'Positiva'), ('no_se_hizo', 'No se hizo')]
TIPO_ACEITE = [('poe', 'POE'), ('mineral', 'Mineral'), ('alquilbenceno', 'Alquilbenceno'), ('otro', 'Otro')]
NIVEL_ACEITE = [('bajo', 'Bajo'), ('normal', 'Normal'), ('alto', 'Alto')]
NIVEL_TRAMPA = [('bajo', 'Bajo'), ('medio', 'Medio'), ('alto', 'Alto'), ('rebosada', 'Rebosada')]
METODO = [('manual', 'Manual'), ('succion', 'Succión con equipo'), ('mixto', 'Mixto')]
BRM = [('bueno', 'Bueno'), ('regular', 'Regular'), ('malo', 'Malo')]
FLUJO = [('correcta', 'Correcta'), ('lenta', 'Lenta'), ('obstruida', 'Obstruida')]


def _opcion(etiqueta, opciones):
    return forms.ChoiceField(label=etiqueta, choices=[('', '—')] + opciones, required=False,
                             widget=forms.Select(attrs=_SELECT))


def _numero(etiqueta):
    return _Medida(label=etiqueta, required=False, max_digits=8, decimal_places=2, min_value=0,
                   widget=forms.TextInput(attrs={**_TEXTO, 'inputmode': 'decimal'}))


def _texto(etiqueta, maximo):
    return forms.CharField(label=etiqueta, required=False, max_length=maximo,
                           widget=forms.TextInput(attrs={**_TEXTO, 'maxlength': maximo}))


class _Bloque(forms.Form):
    """Un bloque del informe. Guardar avance no exige nada; validar_cierre() sí."""
    obligatorios = ()  # (campo, mensaje) cuando el trabajo se hizo

    def _faltan(self):
        for campo, mensaje in self.obligatorios:
            if campo not in self.errors and self.cleaned_data.get(campo) in (None, ''):
                self.add_error(campo, mensaje)

    def limpios(self, anterior):
        """Todo lo que sí se pudo leer; un campo con error conserva su valor anterior."""
        self.is_valid()
        datos = {}
        for nombre in self.fields:
            if nombre in self.cleaned_data:
                valor = self.cleaned_data[nombre]
                if valor not in (None, ''):
                    datos[nombre] = valor if isinstance(valor, str) else float(valor)
            elif nombre in anterior:
                datos[nombre] = anterior[nombre]
        return datos


class CompresorForm(_Bloque):
    cambio = _opcion('¿Se cambió el aceite? *', SI_NO)
    motivo = _texto('Motivo por el que no se cambió *', 200)
    cantidad_retirada = _numero('Cantidad retirada (L) *')
    estado_retirado = _opcion('Estado del aceite retirado', ESTADO_RETIRADO)
    acidez = _opcion('Prueba de acidez', ACIDEZ)
    tipo_aceite = _opcion('Tipo de aceite nuevo *', TIPO_ACEITE)
    marca_viscosidad = _texto('Marca y viscosidad', 100)
    cantidad_cargada = _numero('Cantidad cargada (L) *')
    filtro_aceite = _opcion('Cambió filtro de aceite', SI_NO_NA)
    filtro_deshidratador = _opcion('Cambió filtro deshidratador', SI_NO_NA)
    nivel_final = _opcion('Nivel final *', NIVEL_ACEITE)
    fugas = _opcion('¿Fugas? *', SI_NO)
    presion_succion = _numero('Presión de succión (psi)')
    presion_descarga = _numero('Presión de descarga (psi)')
    amperaje = _numero('Amperaje (A)')

    obligatorios = tuple((c, 'Falta este dato.') for c in
                         ('cantidad_retirada', 'tipo_aceite', 'cantidad_cargada', 'nivel_final', 'fugas'))

    def validar_cierre(self):
        self.is_valid()
        cambio = self.cleaned_data.get('cambio')
        if not cambio:
            if 'cambio' not in self.errors:
                self.add_error('cambio', 'Marca si se cambió el aceite.')
        elif cambio == 'no' and not (self.cleaned_data.get('motivo') or '').strip():
            self.add_error('motivo', 'Escribe por qué no se cambió.')
        elif cambio == 'si':
            self._faltan()


class TrampaInformeForm(_Bloque):
    hecho = _opcion('¿Se hizo el mantenimiento? *', SI_NO)
    motivo = _texto('Motivo por el que no se hizo *', 200)
    nivel = _opcion('Nivel de grasa y sólidos al llegar *', NIVEL_TRAMPA)
    olores = _opcion('¿Olores?', SI_NO)
    rebose = _opcion('¿Rebose?', SI_NO)
    metodo = _opcion('Método *', METODO)
    volumen = _numero('Volumen retirado (L) *')
    lavado = _opcion('Lavado de paredes y rejillas', SI_NO)
    tapa = _opcion('Estado final de la tapa *', BRM)
    rejillas = _opcion('Estado de las rejillas *', BRM)
    tuberias = _opcion('Estado de las tuberías *', BRM)
    flujo = _opcion('Prueba de flujo *', FLUJO)

    obligatorios = tuple((c, 'Falta este dato.') for c in
                         ('nivel', 'metodo', 'volumen', 'tapa', 'rejillas', 'tuberias', 'flujo'))

    def validar_cierre(self):
        self.is_valid()
        hecho = self.cleaned_data.get('hecho')
        if not hecho:
            if 'hecho' not in self.errors:
                self.add_error('hecho', 'Marca si se hizo o no.')
        elif hecho == 'no' and not (self.cleaned_data.get('motivo') or '').strip():
            self.add_error('motivo', 'Escribe por qué no se hizo.')
        elif hecho == 'si':
            self._faltan()


class GeneralForm(_Bloque):
    """Datos de toda la visita."""
    ejecutado_por = _texto('Nombre de quien ejecuta *', 150)
    receptor = _texto('Quién recibió el aceite usado', 200)
    certificado = _texto('Número de certificado de disposición', 100)
    observaciones = forms.CharField(label='Observaciones', required=False, max_length=2000,
                                    widget=forms.Textarea(attrs={**_TEXTO, 'rows': 3}))

    def __init__(self, *args, tipo, **kwargs):
        super().__init__(*args, **kwargs)
        if tipo == TipoServicio.TRAMPAS:
            self.fields['receptor'].label = 'Empresa que recibió los residuos'
