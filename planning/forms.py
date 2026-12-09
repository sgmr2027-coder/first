from django import forms
from django.contrib.auth import get_user_model
from django.utils import timezone

from inventory.models import PlantaElectrica, Rack, Tienda, Zona
from users.models import Rol

from .models import Frecuencia, PlanMantenimiento

# <input type=date> exige ISO; con el locale es-CO Django pondría dd/mm/aaaa.
FECHA_WIDGET = forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}, format='%Y-%m-%d')


def _tecnicos():
    return get_user_model().objects.filter(rol=Rol.TECNICO, activo=True).order_by('first_name', 'username')


def opciones_equipo():
    """Select agrupado: Racks / Plantas, valor 'rack:ID' o 'planta:ID'."""
    racks = [
        (f'rack:{r.pk}', f'{r.tienda.nombre} — {r.id_qr}')
        for r in Rack.objects.filter(activo=True).select_related('tienda').order_by('tienda__nombre', 'id_qr')
    ]
    plantas = [
        (f'planta:{p.pk}', f'{p.tienda.nombre} — {p.id_qr}')
        for p in PlantaElectrica.objects.filter(activo=True).select_related('tienda').order_by('tienda__nombre', 'id_qr')
    ]
    return [('', '— Seleccionar equipo —'), ('Racks', racks), ('Plantas eléctricas', plantas)]


def resolver_equipo(valor):
    tipo, _, pk = (valor or '').partition(':')
    modelo = {'rack': Rack, 'planta': PlantaElectrica}.get(tipo)
    if not modelo or not pk.isdigit():
        return None
    return modelo.objects.filter(pk=pk, activo=True).select_related('tienda').first()


class EquipoField(forms.ChoiceField):
    def __init__(self, **kwargs):
        super().__init__(choices=opciones_equipo, **kwargs)

    def clean(self, value):
        value = super().clean(value)
        equipo = resolver_equipo(value)
        if equipo is None:
            raise forms.ValidationError('Selecciona un equipo válido.')
        return equipo


class TecnicoField(forms.ModelChoiceField):
    def __init__(self, **kwargs):
        kwargs.setdefault('required', False)
        kwargs.setdefault('empty_label', 'Automático (técnico asignado a la tienda)')
        super().__init__(queryset=_tecnicos(), widget=forms.Select(attrs={'class': 'form-select'}), **kwargs)


class PlanForm(forms.ModelForm):
    """Alta / edición de un plan recurrente por el supervisor."""
    equipo = EquipoField(label='Equipo', widget=forms.Select(attrs={'class': 'form-select'}))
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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            # El equipo no se cambia en un plan existente (el historial quedaría mezclado).
            del self.fields['equipo']
        else:
            del self.fields['activo']
            self.fields['fecha_inicio'].initial = timezone.localdate()

    def clean_equipo(self):
        equipo = self.cleaned_data['equipo']
        if equipo.planes.filter(activo=True).exists():
            raise forms.ValidationError('Este equipo ya tiene un plan activo. Edítalo en lugar de crear otro.')
        # La validación del modelo (exactamente un equipo) corre después: se asigna aquí.
        self.instance.rack = equipo if isinstance(equipo, Rack) else None
        self.instance.planta = equipo if isinstance(equipo, PlantaElectrica) else None
        return equipo


class ProgramacionMasivaForm(forms.Form):
    tipo = forms.ChoiceField(
        label='Equipos', choices=[('todos', 'Racks y plantas'), ('racks', 'Solo racks'), ('plantas', 'Solo plantas')],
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
        label='Frecuencia', choices=Frecuencia.choices, initial=Frecuencia.MENSUAL,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    fecha_inicio = forms.DateField(label='Empezar desde', widget=FECHA_WIDGET)
    dias_reparto = forms.IntegerField(
        label='Repartir tiendas en (días hábiles)', initial=20, min_value=1, max_value=120,
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
        help_text='Cada tienda cae en un día distinto para no concentrar la carga; '
                  'los equipos de una misma tienda quedan el mismo día.',
    )
    tecnico = TecnicoField(label='Técnico')
    tolerancia_dias = forms.IntegerField(
        label='Tolerancia (días)', initial=3, min_value=0, max_value=60,
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['fecha_inicio'].initial = timezone.localdate()


class OrdenPuntualForm(forms.Form):
    equipo = EquipoField(label='Equipo', widget=forms.Select(attrs={'class': 'form-select'}))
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
    tecnico = forms.ModelChoiceField(
        label='Técnico',
        queryset=get_user_model().objects.none(),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['tecnico'].queryset = _tecnicos()


class CancelarForm(forms.Form):
    motivo = forms.CharField(
        label='Motivo de cancelación',
        max_length=300,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ej: equipo dado de baja'}),
    )
