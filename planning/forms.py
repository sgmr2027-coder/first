from django import forms
from django.contrib.auth import get_user_model

from users.models import Rol


class ReprogramarForm(forms.Form):
    fecha = forms.DateField(
        label='Nueva fecha',
        # <input type=date> exige ISO; con el locale es-CO Django pondría dd/mm/aaaa.
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}, format='%Y-%m-%d'),
    )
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
        self.fields['tecnico'].queryset = (
            get_user_model().objects.filter(rol=Rol.TECNICO, activo=True).order_by('first_name', 'username')
        )


class CancelarForm(forms.Form):
    motivo = forms.CharField(
        label='Motivo de cancelación',
        max_length=300,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ej: equipo dado de baja'}),
    )
