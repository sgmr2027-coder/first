from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django.core.exceptions import ValidationError

from inventory import normalizacion as norm

from . import correo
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


class _CorreoValido:
    """Aplica las reglas del correo cuando se escribe o se cambia; uno viejo sin tocar no estorba."""

    def clean(self):
        cd = super().clean()
        if cd.get('email') and 'email' in self.changed_data:
            usuario = Tecnico(pk=self.instance.pk, rol=cd.get('rol') or self.instance.rol)
            try:
                cd['email'] = correo.validar(usuario, cd['email'])
            except ValidationError as error:
                self.add_error('email', error)
        return cd


class TecnicoCreationForm(_CorreoValido, _NombreObligatorio, UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = Tecnico
        fields = ('username', 'first_name', 'last_name', 'email')


class TecnicoChangeForm(_CorreoValido, _NombreObligatorio, UserChangeForm):
    class Meta(UserChangeForm.Meta):
        model = Tecnico


def _ruta_zona(zona):
    """«Costa 1 / COSTA 1 - SUR / Sur-CEDI»; el distrito no se repite si el nombre ya empieza por él."""
    partes = [zona.principal.nombre, zona.nombre] if zona.principal else [zona.nombre]
    if zona.distrito and not norm.clave(zona.nombre).startswith(norm.clave(zona.distrito.nombre)):
        partes.insert(0, zona.distrito.nombre)
    return ' / '.join(partes)


@admin.register(Tecnico)
class TecnicoAdmin(BaseUserAdmin):
    form = TecnicoChangeForm
    add_form = TecnicoCreationForm
    list_display = ('username', 'nombre', 'email', 'rol', 'empresa', 'activo', 'is_staff')
    list_select_related = ('empresa',)
    list_filter = ('rol', 'activo', 'zonas', 'empresa')
    search_fields = ('username', 'first_name', 'last_name', 'nombre_completo')
    filter_horizontal = BaseUserAdmin.filter_horizontal + ('zonas',)
    fieldsets = BaseUserAdmin.fieldsets + (
        ('SIGMA', {'fields': ('rol', 'empresa', 'activo', 'nombre_completo', 'zonas')}),
    )
    add_fieldsets = (
        (None, {'classes': ('wide',), 'fields': ('username', 'first_name', 'last_name', 'email', 'password1', 'password2')}),
        ('SIGMA', {'fields': ('rol', 'empresa', 'activo')}),
    )

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        campo = super().formfield_for_manytomany(db_field, request, **kwargs)
        if db_field.name == 'zonas':
            campo.queryset = campo.queryset.select_related('distrito', 'principal')
            campo.label_from_instance = _ruta_zona
        return campo

    @admin.display(description='Nombre completo', ordering='first_name')
    def nombre(self, obj):
        nombre = obj.get_full_name() or obj.nombre_completo
        return nombre or '⚠ Sin nombre: complétalo'
