from django.contrib import admin

from .models import EventoTransporte, Transporte


class EventoInline(admin.TabularInline):
    model = EventoTransporte
    extra = 0
    can_delete = False
    readonly_fields = ('momento', 'usuario', 'accion', 'valor_anterior', 'valor_nuevo', 'comentario')

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Transporte)
class TransporteAdmin(admin.ModelAdmin):
    list_display = ('fecha', 'hora', 'usuario', 'tipo', 'tienda', 'numero_ticket', 'valor_reportado',
                    'valor_aprobado', 'estado')
    list_filter = ('tipo', 'estado', 'fecha')
    search_fields = ('usuario__username', 'usuario__first_name', 'usuario__last_name', 'tienda__nombre',
                     'numero_ticket')
    readonly_fields = [f.name for f in Transporte._meta.fields]
    inlines = [EventoInline]

    def has_add_permission(self, request):
        return False  # se registran desde la app, con sus reglas

    def has_delete_permission(self, request, obj=None):
        return False  # la trazabilidad no se borra
