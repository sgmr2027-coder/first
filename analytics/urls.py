from django.urls import path
from . import views

app_name = 'analytics'
urlpatterns = [
    path('reportes/', views.DashboardView.as_view(), name='dashboard'),
    path('reportes/opciones/', views.OpcionesView.as_view(), name='opciones'),
    path('reportes/exportar/', views.ExportReportesView.as_view(), name='exportar'),
]
