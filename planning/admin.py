from datetime import timedelta

from django.contrib import admin, messages
from django.utils import timezone

from inventory.admin import ZonaFilter
from users.models import Rol

from . import services
from .models import EventoProgramacion, OrdenPreventiva, PlanMantenimiento, PoliticaFrecuencia


class _SinContratistas(admin.ModelAdmin):
    """El selector de técnico nunca ofrece usuarios contratistas."""

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == 'tecnico':
            kwargs['queryset'] = db_field.remote_field.model.objects.exclude(rol=Rol.CONTRATISTA)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(PlanMantenimiento)
class PlanMantenimientoAdmin(_SinContratistas):
    list_display = ('equipo_txt', 'tienda_txt', 'frecuencia', 'fecha_inicio', 'tecnico', 'tolerancia_dias', 'activo')
    list_filter = ('frecuencia', 'activo', ('rack__tienda__zona', ZonaFilter),
                   ('planta__tienda__zona', ZonaFilter), ('aire__tienda__zona', ZonaFilter))
    search_fields = ('rack__id_qr', 'planta__id_qr', 'aire__id_qr', 'rack__tienda__nombre', 'planta__tienda__nombre',
                     'aire__tienda__nombre')
    autocomplete_fields = ('rack', 'planta', 'aire')
    list_editable = ('activo',)
    actions = ['accion_generar', 'accion_replanificar']

    @admin.display(description='Equipo')
    def equipo_txt(self, obj):
        return f'{obj.equipo.nombre_tipo} {obj.equipo.id_qr}'

    @admin.display(description='Tienda')
    def tienda_txt(self, obj):
        return obj.tienda

    def save_model(self, request, obj, form, change):
        if not change:
            obj.creado_por = request.user
        super().save_model(request, obj, form, change)
        campos_ritmo = {'frecuencia', 'fecha_inicio', 'tecnico', 'tolerancia_dias', 'evitar_domingos', 'activo'}
        if not change:
            n = services.generar_ordenes_plan(
                obj, timezone.localdate() + timedelta(days=services.HORIZONTE_DIAS_DEFECTO)
            )
            self.message_user(request, f'Plan creado: {n} preventivos programados.', messages.SUCCESS)
        elif campos_ritmo & set(form.changed_data):
            n = services.replanificar(obj)
            self.message_user(request, f'Plan actualizado: se reprogramaron {n} preventivos futuros.', messages.SUCCESS)

    @admin.action(description='Generar programación (próximos 90 días)')
    def accion_generar(self, request, queryset):
        n = services.generar_ordenes(planes=queryset.filter(activo=True))
        self.message_user(request, f'{n} preventivos nuevos programados.', messages.SUCCESS)

    @admin.action(description='Replanificar órdenes futuras')
    def accion_replanificar(self, request, queryset):
        total = sum(services.replanificar(plan) for plan in queryset)
        self.message_user(request, f'{total} preventivos reprogramados.', messages.SUCCESS)


@admin.register(OrdenPreventiva)
class OrdenPreventivaAdmin(_SinContratistas):
    list_display = ('ticket', 'fecha_programada', 'equipo_txt', 'tienda', 'tecnico', 'estado', 'fecha_limite', 'completada_en')
    list_filter = ('estado', ('tienda__zona', ZonaFilter), 'tecnico', 'fecha_programada')
    search_fields = ('ticket', 'rack__id_qr', 'planta__id_qr', 'aire__id_qr', 'tienda__nombre')
    date_hierarchy = 'fecha_programada'
    raw_id_fields = ('plan', 'rack', 'planta', 'aire', 'registro_rack', 'registro_planta', 'visita_aires')
    readonly_fields = ('ticket', 'programada_por', 'fecha_original', 'fecha_limite', 'iniciada_en', 'completada_en', 'actualizado')

    @admin.display(description='Equipo')
    def equipo_txt(self, obj):
        return obj.equipo.id_qr


@admin.register(PoliticaFrecuencia)
class PoliticaFrecuenciaAdmin(admin.ModelAdmin):
    list_display = ('tipo_equipo', 'frecuencia', 'actualizada_por', 'actualizada')
    readonly_fields = ('actualizada_por', 'actualizada')

    def save_model(self, request, obj, form, change):
        obj.actualizada_por = request.user
        super().save_model(request, obj, form, change)


@admin.register(EventoProgramacion)
class EventoProgramacionAdmin(admin.ModelAdmin):
    """Solo lectura: la línea de tiempo no se edita."""
    list_display = ('momento', 'tipo', 'usuario', 'orden', 'plan', 'detalle')
    list_filter = ('tipo', 'tipo_equipo')
    search_fields = ('orden__ticket', 'detalle', 'usuario__username')
    date_hierarchy = 'momento'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
