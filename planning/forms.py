from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.utils import timezone

from inventory.models import SIN_AIRES, AireAcondicionado, PlantaElectrica, Rack, Tienda, Zona
from users.models import Rol
from users.zonas import limitar_a_zonas, zonas_para_filtro, zonas_visibles

from . import services
from .models import Frecuencia, PlanMantenimiento, PoliticaFrecuencia

# <input type=date> exige ISO; con el locale es-CO Django pondría dd/mm/aaaa.
FECHA_WIDGET = forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}, format='%Y-%m-%d')


def _tecnicos():
    return (get_user_model().objects.filter(rol=Rol.TECNICO, activo=True)
            .order_by('first_name', 'last_name', 'nombre_completo', 'username')
            .prefetch_related('zonas'))


def opciones_equipo(usuario):
    """Select agrupado: Racks / Unidades 1 a 1 / Plantas / Aires, valor 'rack:ID', 'unidad:ID', 'planta:ID'
    o 'aire:ID', solo de las zonas que ve el usuario (los aires, además, de zonas con aires activos).
    Devuelve (opciones, {valor: zona de la tienda})."""
    racks, unidades, plantas, zonas = [], [], [], {}

    def consulta(modelo):
        qs = modelo.objects.filter(activo=True).select_related('tienda__zona').order_by('tienda__nombre', 'id_qr')
        return limitar_a_zonas(qs, usuario)

    def opcion(tipo, e):
        valor = f'{tipo}:{e.pk}'
        if e.tienda.zona_id:
            zonas[valor] = e.tienda.zona
        return valor, f'{e.tienda.nombre} — {e.id_qr}'

    for r in consulta(Rack):
        grupo, tipo = (unidades, 'unidad') if r.es_unidad else (racks, 'rack')
        grupo.append(opcion(tipo, r))
    plantas = [opcion('planta', p) for p in consulta(PlantaElectrica)]
    aires = [opcion('aire', a) for a in consulta(AireAcondicionado).filter(tienda__zona__aires_activo=True)]
    opciones = [('', '— Seleccionar equipo —'), ('Racks', racks), ('Unidades 1 a 1', unidades),
                ('Plantas eléctricas', plantas), ('Aires acondicionados', aires)]
    return opciones, zonas


def resolver_equipo(valor, usuario):
    tipo, _, pk = (valor or '').partition(':')
    consulta = {
        'rack': Rack.objects.filter(clase=Rack.Clase.RACK),
        'unidad': Rack.objects.filter(clase=Rack.Clase.UNIDAD),
        'planta': PlantaElectrica.objects.all(),
        'aire': AireAcondicionado.objects.filter(tienda__zona__aires_activo=True),
    }.get(tipo)
    if consulta is None or not pk.isdigit():
        return None
    return limitar_a_zonas(consulta, usuario).filter(pk=pk, activo=True).select_related('tienda__zona').first()


class EquipoSelect(forms.Select):
    """Cada opción lleva la zona de su tienda, para reordenar los técnicos al elegirla."""
    zonas = {}

    def create_option(self, name, value, *args, **kwargs):
        opcion = super().create_option(name, value, *args, **kwargs)
        zona = self.zonas.get(value)
        if zona:
            opcion['attrs'].update({'data-zona': zona.pk, 'data-zona-nombre': zona.nombre})
        return opcion


class TecnicoSelect(forms.Select):
    zonas = {}  # {id del técnico: 'ids de sus zonas'}

    def create_option(self, name, value, *args, **kwargs):
        opcion = super().create_option(name, value, *args, **kwargs)
        if value in self.zonas:
            opcion['attrs']['data-zona'] = self.zonas[value]
        return opcion


class EquipoField(forms.ChoiceField):
    widget = EquipoSelect
    usuario = None

    def preparar(self, usuario):
        """Limita las opciones (y la validación) a las zonas del usuario."""
        self.usuario = usuario
        self.choices, self.widget.zonas = opciones_equipo(usuario)

    def clean(self, value):
        value = super().clean(value)
        equipo = resolver_equipo(value, self.usuario)
        if equipo is None:
            raise forms.ValidationError('Selecciona un equipo válido.')
        return equipo


class TecnicoField(forms.ModelChoiceField):
    """El coordinador elige quién hace el preventivo (obligatorio salvo que se indique).
    Todos los técnicos se pueden elegir; la zona solo ordena la lista."""
    def __init__(self, **kwargs):
        kwargs.setdefault('empty_label', '— Seleccionar técnico —')
        kwargs.setdefault('error_messages', {'required': 'Elige el técnico que hará el preventivo.'})
        super().__init__(queryset=_tecnicos(), widget=TecnicoSelect(attrs={'class': 'form-select'}), **kwargs)

    def label_from_instance(self, obj):
        zonas = ', '.join(z.nombre for z in obj.zonas.all())
        return f'{obj.nombre_visible} · {zonas}' if zonas else obj.nombre_visible

    def agrupar(self, usuario, zona=None):
        """Con la zona de la tienda: primero sus técnicos y luego «Otras zonas».
        Sin ella (varias tiendas): un grupo por zona, primero las del coordinador."""
        tecnicos = list(self.queryset)
        if zona:
            de_zona = [t for t in tecnicos if zona in t.zonas.all()]
            grupos = [(f'{zona.nombre} (zona de la tienda)', de_zona),
                      ('Otras zonas', [t for t in tecnicos if t not in de_zona])]
        else:
            propias = zonas_visibles(usuario) or set()
            por_zona, sin_zona = {}, []
            for t in tecnicos:
                zonas = sorted(t.zonas.all(), key=lambda z: (z.pk not in propias, z.nombre))
                if zonas:
                    por_zona.setdefault(zonas[0], []).append(t)
                else:
                    sin_zona.append(t)
            grupos = [(z.nombre, por_zona[z])
                      for z in sorted(por_zona, key=lambda z: (z.pk not in propias, z.nombre))]
            grupos.append(('Sin zona', sin_zona))
        self.widget.zonas = {t.pk: ' '.join(str(z.pk) for z in t.zonas.all()) for t in tecnicos}
        self.choices = [('', self.empty_label)] + [
            (titulo, [(t.pk, self.label_from_instance(t)) for t in lista]) for titulo, lista in grupos if lista
        ]


def reglas_frecuencia():
    """{'rack': 'mensual', ...} — reglas vigentes del jefe."""
    return dict(PoliticaFrecuencia.objects.values_list('tipo_equipo', 'frecuencia'))


class PlanForm(forms.ModelForm):
    """Alta / edición de un plan recurrente por el coordinador."""
    equipo = EquipoField(label='Equipo', widget=EquipoSelect(attrs={'class': 'form-select'}))
    tecnico = TecnicoField(label='Técnico')

    class Meta:
        model = PlanMantenimiento
        fields = ['frecuencia', 'fecha_inicio', 'tecnico', 'tolerancia_dias',
                  'duracion_estimada_min', 'evitar_domingos', 'activo', 'notas']
        widgets = {
            'frecuencia': forms.Select(attrs={'class': 'form-select'}),
            'fecha_inicio': FECHA_WIDGET,
            'tolerancia_dias': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'max': 60}),
            'duracion_estimada_min': forms.NumberInput(attrs={'class': 'form-control', 'min': 5}),
            'evitar_domingos': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'activo': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'notas': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
        }
        labels = {'fecha_inicio': 'Primera fecha', 'tolerancia_dias': 'Tolerancia (días)'}

    def __init__(self, *args, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            # El equipo no se cambia en un plan existente (el historial quedaría mezclado).
            del self.fields['equipo']
            zona = self.instance.tienda.zona
        else:
            del self.fields['activo']
            self.fields['fecha_inicio'].initial = timezone.localdate()
            self.fields['equipo'].preparar(usuario)
            zona = self.fields['equipo'].widget.zonas.get(self['equipo'].value())
        self.fields['tecnico'].agrupar(usuario, zona)

    def clean_equipo(self):
        equipo = self.cleaned_data['equipo']
        if equipo.planes.filter(activo=True).exists():
            raise forms.ValidationError('Este equipo ya tiene un plan activo. Edítalo en lugar de crear otro.')
        # La validación del modelo (exactamente un equipo) corre después: se asigna aquí.
        self.instance.rack = equipo if isinstance(equipo, Rack) else None
        self.instance.planta = equipo if isinstance(equipo, PlantaElectrica) else None
        self.instance.aire = equipo if isinstance(equipo, AireAcondicionado) else None
        return equipo

    def clean(self):
        datos = super().clean()
        equipo = self.instance.equipo if self.instance.pk else datos.get('equipo')
        frecuencia = datos.get('frecuencia')
        if equipo and frecuencia:
            try:
                services.validar_frecuencia(equipo, frecuencia)
            except ValidationError as e:
                self.add_error('frecuencia', e)
        return datos


class FrecuenciasForm(forms.Form):
    """Regla del jefe: frecuencia obligatoria por tipo de equipo."""
    rack = forms.ChoiceField(label='Racks de refrigeración', required=False,
                             choices=[('', 'Sin regla (libre)')] + list(Frecuencia.choices),
                             widget=forms.Select(attrs={'class': 'form-select'}))
    unidad = forms.ChoiceField(label='Unidades 1 a 1', required=False,
                               choices=[('', 'Sin regla (libre)')] + list(Frecuencia.choices),
                               widget=forms.Select(attrs={'class': 'form-select'}))
    planta = forms.ChoiceField(label='Plantas eléctricas', required=False,
                               choices=[('', 'Sin regla (libre)')] + list(Frecuencia.choices),
                               widget=forms.Select(attrs={'class': 'form-select'}))
    aire = forms.ChoiceField(label='Aires acondicionados', required=False,
                             choices=[('', 'Sin regla (libre)')] + list(Frecuencia.choices),
                             widget=forms.Select(attrs={'class': 'form-select'}))
    ajustar_planes = forms.BooleanField(
        label='Ajustar también los planes existentes que tengan otra frecuencia', required=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        help_text='Sus preventivos futuros sin iniciar se cancelan y se reprograman con la nueva frecuencia.',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for tipo, frecuencia in reglas_frecuencia().items():
            self.fields[tipo].initial = frecuencia


class ProgramacionMasivaForm(forms.Form):
    tipo = forms.ChoiceField(
        label='Equipos', choices=[('todos', 'Todos los equipos'), ('racks', 'Solo racks'),
                                  ('unidades', 'Solo unidades 1 a 1'), ('plantas', 'Solo plantas'),
                                  ('aires', 'Solo aires acondicionados')],
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    zona = forms.ModelChoiceField(
        label='Zona', queryset=Zona.objects.filter(activo=True), required=False, empty_label='Todas las zonas',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    tienda = forms.ModelChoiceField(
        label='Tienda', queryset=Tienda.objects.all(), required=False, empty_label='Todas las tiendas',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    frecuencia = forms.ChoiceField(
        label='Frecuencia', choices=[('regla', 'Según la regla del jefe')] + list(Frecuencia.choices), initial='regla',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    fecha_inicio = forms.DateField(label='Empezar desde', widget=FECHA_WIDGET)
    dias_reparto = forms.IntegerField(
        label='Repartir tiendas en (días hábiles)', initial=20, min_value=1, max_value=120,
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
        help_text='Cada tienda cae en un día distinto para no concentrar la carga; '
                  'los equipos de una misma tienda quedan el mismo día.',
    )
    tecnico = TecnicoField(
        label='Técnico', required=False, empty_label='El asignado a cada tienda (Asignaciones de preventivos)',
    )
    tolerancia_dias = forms.IntegerField(
        label='Tolerancia (días)', initial=3, min_value=0, max_value=60,
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
    )

    def __init__(self, *args, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['fecha_inicio'].initial = timezone.localdate()
        zonas = zonas_para_filtro(usuario)
        self.fields['zona'].queryset = Zona.objects.filter(pk__in=[z.pk for z in zonas])
        self.fields['zona'].choices = [('', 'Todas las zonas')] + [(z.pk, z.etiqueta) for z in zonas]
        self.fields['tienda'].queryset = limitar_a_zonas(self.fields['tienda'].queryset, usuario, 'zona_id')
        self.fields['tecnico'].agrupar(usuario)

    def clean_frecuencia(self):
        valor = self.cleaned_data['frecuencia']
        return None if valor == 'regla' else valor


class ProgramarAiresForm(forms.Form):
    """Programa de una vez los aires (sin plan) de UNA tienda: misma fecha y técnico."""
    aires = forms.ModelMultipleChoiceField(
        queryset=AireAcondicionado.objects.none(), label='Aires a programar',
        widget=forms.CheckboxSelectMultiple,
        error_messages={'required': 'Marca al menos un aire.'},
    )
    frecuencia = forms.ChoiceField(label='Frecuencia', choices=list(Frecuencia.choices), initial=Frecuencia.MENSUAL,
                                   widget=forms.Select(attrs={'class': 'form-select'}))
    fecha = forms.DateField(label='Fecha de la primera visita', widget=FECHA_WIDGET)
    tecnico = TecnicoField(label='Técnico')
    tolerancia_dias = forms.IntegerField(
        label='Tolerancia (días)', initial=3, min_value=0, max_value=60,
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
    )

    def __init__(self, *args, usuario, tienda, **kwargs):
        super().__init__(*args, **kwargs)
        campo = self.fields['aires']
        campo.queryset = (AireAcondicionado.objects
                          .filter(tienda=tienda, activo=True, tienda__zona__aires_activo=True)
                          .exclude(planes__activo=True).select_related('tienda__zona').order_by('ubicacion', 'id_qr'))
        campo.label_from_instance = lambda a: f'{a.id_qr} · {a.get_tipo_display()} · {a.ubicacion}'
        campo.initial = [a.pk for a in campo.queryset]
        regla = reglas_frecuencia().get('aire')
        if regla:
            self.fields['frecuencia'].initial = regla
        self.fields['fecha'].initial = timezone.localdate()
        self.fields['tecnico'].agrupar(usuario, tienda.zona)

    def clean_fecha(self):
        fecha = self.cleaned_data['fecha']
        if fecha < timezone.localdate():
            raise forms.ValidationError('No se puede programar en una fecha pasada.')
        return fecha

    def clean_frecuencia(self):
        valor = self.cleaned_data['frecuencia']
        regla = reglas_frecuencia().get('aire')
        if regla and valor != regla:
            raise forms.ValidationError(
                f'El jefe definió que los aires se programan con frecuencia {Frecuencia(regla).label.lower()}.')
        return valor


class OrdenPuntualForm(forms.Form):
    equipo = EquipoField(label='Equipo', widget=EquipoSelect(attrs={'class': 'form-select'}))
    fecha = forms.DateField(label='Fecha', widget=FECHA_WIDGET)
    tecnico = TecnicoField(label='Técnico')
    tolerancia_dias = forms.IntegerField(
        label='Tolerancia (días)', initial=3, min_value=0, max_value=60,
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
    )
    notas = forms.CharField(
        label='Notas', required=False, max_length=300,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ej: revisión previa a temporada alta'}),
    )

    def __init__(self, *args, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['equipo'].preparar(usuario)
        self.fields['tecnico'].agrupar(usuario, self.fields['equipo'].widget.zonas.get(self['equipo'].value()))

    def clean_fecha(self):
        fecha = self.cleaned_data['fecha']
        if fecha < timezone.localdate():
            raise forms.ValidationError('No se puede programar en una fecha pasada.')
        return fecha


class ReprogramarForm(forms.Form):
    fecha = forms.DateField(label='Nueva fecha', widget=FECHA_WIDGET)
    motivo = forms.CharField(
        label='Motivo',
        max_length=300,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ej: tienda en inventario, sin acceso'}),
    )


class AsignarTecnicoForm(forms.Form):
    tecnico = TecnicoField(label='Técnico')
    motivo = forms.CharField(
        label='Motivo del cambio', required=False, max_length=200,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ej: incapacidad, cambio de ruta'}),
    )

    def __init__(self, *args, usuario, zona, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['tecnico'].agrupar(usuario, zona)


class CancelarForm(forms.Form):
    motivo = forms.CharField(
        label='Motivo de cancelación',
        max_length=300,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ej: equipo dado de baja'}),
    )
