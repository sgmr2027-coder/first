from django.urls import path

from . import views, views_zonas

app_name = 'inventory'
urlpatterns = [
    path('equipos/', views.EquiposView.as_view(), name='equipos'),
    path('equipos/registrar/', views.RegistrarEquipoView.as_view(), name='registrar'),
    path('equipos/verificar-codigo/', views.VerificarCodigoView.as_view(), name='verificar_codigo'),
    path('equipos/marcas/', views.MarcasView.as_view(), name='marcas'),
    path('zonas/', views_zonas.ZonasView.as_view(), name='zonas'),
]
