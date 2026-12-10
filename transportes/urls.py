from django.urls import path

from . import views

app_name = 'transportes'

urlpatterns = [
    path('transportes/', views.MisTransportesView.as_view(), name='mis'),
    path('transportes/registrar/', views.RegistrarView.as_view(), name='registrar'),
    path('transportes/revisar/', views.BandejaView.as_view(), name='bandeja'),
    path('transportes/<int:pk>/', views.DetalleView.as_view(), name='detalle'),
    path('transportes/<int:pk>/corregir/', views.CorregirView.as_view(), name='corregir'),
]
