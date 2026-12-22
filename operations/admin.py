from django.contrib import admin
from .models import RegistroActividad, RevisionAire, VisitaAires


@admin.register(RegistroActividad)
class RegistroActividadAdmin(admin.ModelAdmin):
    list_display = ('id', 'rack', 'tecnico', 'tipo_actividad', 'hora_inicio', 'hora_fin', 'cerrado')
    list_filter = ('tipo_actividad', 'cerrado')
    search_fields = ('rack__id_qr', 'tecnico__username')
    readonly_fields = ('hora_inicio', 'hora_fin')

class RevisionAireInline(admin.TabularInline):
    model = RevisionAire
    extra = 0
    raw_id_fields = ('aire', 'orden')
    fields = ('aire', 'revisado', 'motivo', 'orden', 'datos')


@admin.register(VisitaAires)
class VisitaAiresAdmin(admin.ModelAdmin):
    list_display = ('id', 'tienda', 'tecnico', 'hora_inicio', 'hora_fin', 'cerrado')
    list_filter = ('cerrado', 'tienda__zona')
    search_fields = ('tienda__nombre', 'tecnico__username')
    readonly_fields = ('hora_inicio',)
    inlines = [RevisionAireInline]
