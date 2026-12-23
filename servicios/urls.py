from django.urls import path

from . import views

app_name = 'servicios'

urlpatterns = [
    path('servicios/', views.ListaView.as_view(), name='lista'),
    path('servicios/programar/', views.ProgramarView.as_view(), name='programar'),
    path('servicios/planes/', views.PlanesView.as_view(), name='planes'),
    path('servicios/planes/<int:plan_id>/', views.PlanEditarView.as_view(), name='plan_editar'),
    path('servicios/generar/', views.GenerarView.as_view(), name='generar'),
    path('servicios/exportar/', views.ExportarView.as_view(), name='exportar'),
    path('servicios/contratistas/', views.ContratistasView.as_view(), name='contratistas'),
    path('servicios/contratistas/<int:empresa_id>/', views.ContratistaEditarView.as_view(), name='contratista'),
    path('servicios/orden/<int:orden_id>/', views.OrdenView.as_view(), name='orden'),
    path('servicios/orden/<int:orden_id>/iniciar/', views.IniciarView.as_view(), name='iniciar'),
    path('servicios/orden/<int:orden_id>/informe/', views.InformeView.as_view(), name='informe'),
    path('servicios/orden/<int:orden_id>/pdf/', views.PDFView.as_view(), name='pdf'),
    path('mis-trabajos/', views.MisTrabajosView.as_view(), name='mis'),
]
