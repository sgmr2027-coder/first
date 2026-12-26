from django.urls import path

from . import views

app_name = 'correctivos'

urlpatterns = [
    path('correctivos/', views.ListaView.as_view(), name='lista'),
    path('correctivos/nuevo/', views.NuevoView.as_view(), name='nuevo'),
    path('correctivos/tienda/<int:pk>/', views.TiendaView.as_view(), name='tienda'),
    path('correctivos/<int:pk>/', views.DetalleView.as_view(), name='detalle'),
    path('correctivos/<int:pk>/editar/', views.EditarView.as_view(), name='editar'),
    path('correctivos/<int:pk>/aprobar/', views.AprobarView.as_view(), name='aprobar'),
    path('correctivos/<int:pk>/devolver/', views.DevolverView.as_view(), name='devolver'),
    path('correctivos/<int:pk>/eliminar/', views.EliminarView.as_view(), name='eliminar'),
    path('correctivos/<int:pk>/pdf/', views.PDFView.as_view(), name='pdf'),
]
