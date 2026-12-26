"""Solo lectura: los informes se crean, firman y aprueban desde la app, con sus reglas."""
from django.contrib import admin

from firmas.admin import SoloLectura

from .models import Evento, InformeCorrectivo


class EventoInline(admin.TabularInline):
    model = Evento
    extra = 0
    can_delete = False
    fields = readonly_fields = ('momento', 'tipo', 'usuario', 'detalle')

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(InformeCorrectivo)
class InformeCorrectivoAdmin(SoloLectura):
    list_display = ('ticket', 'tienda', 'tecnico', 'estado', 'es_use', 'afecta_sgen', 'enviado_en')
    list_filter = ('estado', 'es_use', 'afecta_sgen')
    search_fields = ('ticket', 'tienda__nombre', 'tienda__codigo', 'tecnico__username')
    list_select_related = ('tienda', 'tecnico')
    inlines = [EventoInline]
