from django.contrib import admin

from inventory.admin import ZonaFilter

from .models import EmpresaContratista, EventoServicio, ItemServicio, OrdenServicio, PlanServicio, TrampaGrasa


@admin.register(EmpresaContratista)
class EmpresaContratistaAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'nit', 'telefono', 'activo', 'reporta_en_sigma')
    list_filter = ('activo', 'reporta_en_sigma')
    search_fields = ('nombre', 'nit')


@admin.register(TrampaGrasa)
class TrampaGrasaAdmin(admin.ModelAdmin):
    list_display = ('id_qr', 'tienda', 'ubicacion', 'capacidad_litros', 'activo')
    list_filter = ('activo', ('tienda__zona', ZonaFilter))
    search_fields = ('id_qr', 'tienda__nombre', 'ubicacion')
    readonly_fields = ('registrado_por', 'registrado_en')


class _SoloConsulta(admin.ModelAdmin):
    """Se programan y diligencian desde SIGMA: aquí solo se consultan."""

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class ItemInline(admin.TabularInline):
    model = ItemServicio
    extra = 0


class EventoInline(admin.TabularInline):
    model = EventoServicio
    extra = 0


@admin.register(OrdenServicio)
class OrdenServicioAdmin(_SoloConsulta):
    list_display = ('ticket', 'tipo', 'tienda', 'fecha_programada', 'estado', 'empresa', 'tecnico')
    list_filter = ('tipo', 'estado', 'empresa')
    search_fields = ('ticket', 'tienda__nombre')
    list_select_related = ('tienda', 'empresa', 'tecnico')
    inlines = [ItemInline, EventoInline]


@admin.register(PlanServicio)
class PlanServicioAdmin(_SoloConsulta):
    list_display = ('tienda', 'tipo', 'frecuencia', 'fecha_inicio', 'empresa', 'tecnico', 'activo')
    list_filter = ('tipo', 'activo')
    list_select_related = ('tienda', 'empresa', 'tecnico')
