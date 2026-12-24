from django.urls import path

from . import views

app_name = 'firmas'

urlpatterns = [
    path('datos-personales/', views.documentos_publicos, name='documentos'),
    path('datos-personales/aceptar/', views.aceptar, name='aceptar'),
    path('datos-personales/constancia/', views.constancia, name='constancia'),
    path('mi-firma/', views.mi_firma, name='mi_firma'),
    path('mi-firma/registrar/', views.registrar, name='registrar'),
    path('mi-firma/imagen/', views.imagen, name='imagen'),
    path('firmas/firmar/', views.firmar, name='firmar'),
]
