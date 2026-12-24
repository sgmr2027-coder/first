"""Solo lectura: las aceptaciones y firmas son prueba y no se tocan."""
from django.contrib import admin

from .models import Aceptacion, FirmaDibujada, FirmaInforme, VersionDocumento


class SoloLectura(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(VersionDocumento)
class VersionDocumentoAdmin(SoloLectura):
    list_display = ('tipo', 'version', 'creada', 'huella')
    list_filter = ('tipo',)


@admin.register(Aceptacion)
class AceptacionAdmin(SoloLectura):
    list_display = ('nombre', 'documento', 'aceptada_en', 'retirada_en')
    list_filter = ('documento__tipo', 'documento__version')
    search_fields = ('nombre', 'usuario__username')
    list_select_related = ('documento',)


@admin.register(FirmaDibujada)
class FirmaDibujadaAdmin(SoloLectura):
    list_display = ('usuario', 'activa', 'creada')
    exclude = ('imagen',)
    list_select_related = ('usuario',)


@admin.register(FirmaInforme)
class FirmaInformeAdmin(SoloLectura):
    list_display = ('nombre', 'papel', 'cargo', 'metodo', 'firmada_en')
    list_filter = ('papel', 'metodo')
    search_fields = ('nombre', 'usuario__username')
