from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.forms import UserChangeForm, UserCreationForm

from .models import Tecnico

AVISO_NOMBRE = 'Escribe el nombre completo (nombres y apellidos): es lo que se ve en las listas para elegir técnico.'


class _NombreObligatorio:
    """Exige nombre y apellido para que nadie aparezca en la app solo con su usuario."""

    def clean(self):
        cd = super().clean()
        nombre = f"{cd.get('first_name') or ''} {cd.get('last_name') or ''}".strip()
        if not nombre and not (cd.get('nombre_completo') or '').strip():
            self.add_error('first_name' if 'first_name' in self.fields else 'nombre_completo', AVISO_NOMBRE)
        return cd


class TecnicoCreationForm(_NombreObligatorio, UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = Tecnico
        fields = ('username', 'first_name', 'last_name')


class TecnicoChangeForm(_NombreObligatorio, UserChangeForm):
    class Meta(UserChangeForm.Meta):
        model = Tecnico


@admin.register(Tecnico)
class TecnicoAdmin(BaseUserAdmin):
    form = TecnicoChangeForm
    add_form = TecnicoCreationForm
    list_display = ('username', 'nombre', 'rol', 'empresa', 'activo', 'is_staff')
    list_select_related = ('empresa',)
    list_filter = ('rol', 'activo', 'zonas', 'empresa')
    search_fields = ('username', 'first_name', 'last_name', 'nombre_completo')
    filter_horizontal = BaseUserAdmin.filter_horizontal + ('zonas',)
    fieldsets = BaseUserAdmin.fieldsets + (
        ('SIGMA', {'fields': ('rol', 'empresa', 'activo', 'nombre_completo', 'zonas')}),
    )
    add_fieldsets = (
        (None, {'classes': ('wide',), 'fields': ('username', 'first_name', 'last_name', 'password1', 'password2')}),
        ('SIGMA', {'fields': ('rol', 'empresa', 'activo')}),
    )

    @admin.display(description='Nombre completo', ordering='first_name')
    def nombre(self, obj):
        nombre = obj.get_full_name() or obj.nombre_completo
        return nombre or '⚠ Sin nombre: complétalo'
