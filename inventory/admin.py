from django.contrib import admin
from django.db.models import Count, Q

from users.models import Rol
from .models import (
    Marca, Distrito, Zona, Tienda, Rack, Compresor, PlantaElectrica, RegistroPlanta,
    AsignacionTecnico, AireAcondicionado, CamaraFrigorifica, Evaporador, ModuloNevera, Nevera, MAX_FILAS,
)


@admin.register(Marca)
class MarcaAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'tipo_equipo', 'para_aires', 'activo', 'creada_por', 'creada')
    list_filter = ('tipo_equipo', 'para_aires', 'activo')
    search_fields = ('nombre',)
    readonly_fields = ('creada_por', 'creada')


@admin.register(Distrito)
class DistritoAdmin(admin.ModelAdmin):
    list_display = ('nombre',)
    search_fields = ('nombre',)


class ZonaFilter(admin.RelatedFieldListFilter):
    """Filtro por zona del admin: elegir una con subzonas incluye las de ellas."""

    def queryset(self, request, queryset):
        if not self.lookup_val:
            return super().queryset(request, queryset)
        zonas = Zona.objects.filter(Q(pk__in=self.lookup_val) | Q(principal_id__in=self.lookup_val))
        return queryset.filter(**{f'{self.field_path}__in': zonas.values('pk')})


@admin.register(Zona)
class ZonaAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'distrito', 'principal', 'tiene_subzonas', 'encargado', 'total_tiendas',
                    'aires_activo', 'activo')
    list_select_related = ('distrito', 'principal', 'encargado')
    list_filter = ('distrito', 'tiene_subzonas')
    search_fields = ('nombre',)
    list_editable = ('aires_activo', 'activo')

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            n_propias=Count('tiendas', distinct=True), n_subzonas=Count('subzonas__tiendas', distinct=True))

    @admin.display(description='Tiendas')
    def total_tiendas(self, obj):
        return obj.n_propias + obj.n_subzonas


@admin.register(Tienda)
class TiendaAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'codigo', 'zona', 'direccion')
    list_filter = (('zona', ZonaFilter),)
    search_fields = ('nombre', 'codigo')
    list_editable = ('zona',)


@admin.register(AsignacionTecnico)
class AsignacionTecnicoAdmin(admin.ModelAdmin):
    list_display = ('tecnico', 'tienda', 'zona_tienda', 'especialidad', 'activo')
    list_filter = ('especialidad', 'activo', ('tienda__zona', ZonaFilter), 'tecnico')
    search_fields = ('tecnico__username', 'tecnico__first_name', 'tecnico__last_name', 'tienda__nombre')
    list_editable = ('activo',)
    autocomplete_fields = ('tienda',)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == 'tecnico':
            kwargs['queryset'] = db_field.remote_field.model.objects.exclude(rol=Rol.CONTRATISTA)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    @admin.display(description='Zona')
    def zona_tienda(self, obj):
        return obj.tienda.zona


class CompresorInline(admin.TabularInline):
    model = Compresor
    extra = 0
    fields = ('numero', 'temperatura', 'modelo', 'serie')


@admin.register(Rack)
class RackAdmin(admin.ModelAdmin):
    list_display = ('id_qr', 'clase', 'tienda', 'marca', 'modelo', 'serie', 'refigerante', 'compresores_media',
                    'compresores_baja', 'potencia_hp', 'capacidad_btu', 'voltaje', 'fases', 'corriente_nominal',
                    'corriente_maxima', 'activo', 'registrado_por')
    list_filter = ('clase', 'marca', 'refigerante', 'activo', 'tienda')
    search_fields = ('id_qr', 'marca', 'modelo', 'serie', 'tienda__nombre')
    readonly_fields = ('registrado_por', 'registrado_en')
    inlines = [CompresorInline]


@admin.register(PlantaElectrica)
class PlantaElectricaAdmin(admin.ModelAdmin):
    list_display = ('id_qr', 'tienda', 'marca', 'modelo', 'serie', 'capacidad_kva', 'ubicacion', 'activo', 'registrado_por')
    list_filter = ('marca', 'activo', 'tienda')
    readonly_fields = ('registrado_por', 'registrado_en')
    search_fields = ('id_qr', 'marca', 'modelo', 'serie')
    list_editable = ('activo',)


@admin.register(AireAcondicionado)
class AireAcondicionadoAdmin(admin.ModelAdmin):
    list_display = ('id_qr', 'tienda', 'tipo', 'marca', 'modelo', 'serie', 'capacidad_btu', 'ubicacion', 'activo',
                    'registrado_por')
    list_filter = ('tipo', 'marca', 'activo', 'tienda')
    readonly_fields = ('registrado_por', 'registrado_en')
    search_fields = ('id_qr', 'marca', 'modelo', 'serie', 'tienda__nombre')
    list_editable = ('activo',)


class FilaFrioInline(admin.TabularInline):
    extra = 0
    min_num, max_num = 1, MAX_FILAS

    def get_formset(self, request, obj=None, **kwargs):
        return super().get_formset(request, obj, validate_min=True, validate_max=True, **kwargs)
    fields = ('numero', 'medida_m', 'motores', 'vatiaje', 'voltaje')


class ModuloNeveraInline(FilaFrioInline):
    model = ModuloNevera


class EvaporadorInline(FilaFrioInline):
    model = Evaporador


class EquipoFrioAdmin(admin.ModelAdmin):
    list_display = ('id_qr', 'tienda', 'marca', 'modelo', 'serie', 'conexion', 'rack', 'defrost', 'activo',
                    'registrado_por')
    list_select_related = ('tienda', 'rack__tienda', 'registrado_por')
    list_filter = ('conexion', 'defrost', 'marca', 'activo', 'tienda')
    search_fields = ('id_qr', 'marca', 'modelo', 'serie', 'tienda__nombre')
    readonly_fields = ('registrado_por', 'registrado_en')


@admin.register(Nevera)
class NeveraAdmin(EquipoFrioAdmin):
    inlines = [ModuloNeveraInline]


@admin.register(CamaraFrigorifica)
class CamaraFrigorificaAdmin(EquipoFrioAdmin):
    list_display = ('temperatura',) + EquipoFrioAdmin.list_display
    list_display_links = ('id_qr',)
    list_filter = ('temperatura',) + EquipoFrioAdmin.list_filter
    inlines = [EvaporadorInline]


@admin.register(RegistroPlanta)
class RegistroPlantaAdmin(admin.ModelAdmin):
    list_display = ('planta', 'tecnico', 'fecha', 'hora_inicio', 'hora_fin', 'cerrado')
    list_filter = ('cerrado', 'fecha', 'planta__tienda')
    search_fields = ('planta__id_qr', 'planta__tienda__nombre', 'tecnico__username')
    readonly_fields = ('hora_inicio',)

    fieldsets = (
        ('Identificación', {
            'fields': ('planta', 'tecnico', 'fecha', 'hora_inicio', 'hora_fin', 'cerrado')
        }),
        ('Batería', {
            'fields': ('bateria_cantidad', 'bateria_modelo',
                       'bateria_fecha_instalacion', 'bateria_estado_cargador', 'bateria_nivel_carga')
        }),
        ('Fluidos y componentes', {
            'fields': ('fugas_aceite_combustible', 'nivel_combustible', 'tipo_radiador',
                       'nivel_agua_radiador', 'nivel_aceite', 'horas_funcionamiento', 'obstruccion')
        }),
        ('Voltajes L-L', {
            'fields': ('voltaje_l1l2', 'voltaje_l2l3', 'voltaje_l1l3')
        }),
        ('Voltajes L-N', {
            'fields': ('voltaje_l1n', 'voltaje_l2n', 'voltaje_l3n')
        }),
        ('Amperajes', {
            'fields': ('amperaje_a1', 'amperaje_a2', 'amperaje_a3')
        }),
        ('Lectura de datos', {
            'fields': ('voltaje_generador', 'frecuencia_hz', 'rpm', 'voltaje_dc_cargador')
        }),
        ('Arranque / Transferencia', {
            'fields': ('arranque_vacio', 'prueba_transferencia_carga')
        }),
        ('Observaciones', {
            'fields': ('observaciones',)
        }),
    )
