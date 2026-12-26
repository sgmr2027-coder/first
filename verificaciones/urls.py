from django.urls import path

from . import views, views_gestion, views_tandas

app_name = 'verificaciones'
urlpatterns = [
    path('verificaciones/', views.TiendasView.as_view(), name='tiendas'),
    path('verificaciones/tienda/<int:tienda_id>/', views.TiendaView.as_view(), name='tienda'),
    path('verificaciones/tienda/<int:tienda_id>/nuevo/', views.NuevoView.as_view(), name='nuevo'),
    path('verificaciones/equipo/<str:tipo>/<int:equipo_id>/', views.EquipoView.as_view(), name='equipo'),
    path('verificaciones/<int:pk>/', views.DetalleView.as_view(), name='detalle'),
    path('verificaciones/<int:pk>/continuar/', views.TomarView.as_view(), name='tomar'),
    path('verificaciones/por-aprobar/', views_gestion.PorAprobarView.as_view(), name='por_aprobar'),
    path('verificaciones/<int:pk>/revisar/', views_gestion.RevisarView.as_view(), name='revisar'),
    path('verificaciones/<int:pk>/devolver/', views_gestion.DevolverView.as_view(), name='devolver'),
    path('verificaciones/tandas/', views_tandas.TandasView.as_view(), name='tandas'),
    path('verificaciones/tandas/nueva/', views_tandas.TandaEditarView.as_view(), name='tanda_nueva'),
    path('verificaciones/tandas/<int:pk>/', views_tandas.TandaEditarView.as_view(), name='tanda_editar'),
    path('verificaciones/<int:pk>/fotos/', views.SubirFotoView.as_view(), name='subir_foto'),
    path('verificaciones/fotos/<int:foto_id>/', views.FotoView.as_view(), name='foto'),
    path('verificaciones/fotos/<int:foto_id>/eliminar/', views.EliminarFotoView.as_view(), name='eliminar_foto'),
]
