from django.urls import path

from . import views

app_name = 'planning'

urlpatterns = [
    path('programacion/', views.CalendarioView.as_view(), name='calendario'),
    path('programacion/planes/', views.PlanesView.as_view(), name='planes'),
    path('programacion/planes/nuevo/', views.PlanFormView.as_view(), name='plan_nuevo'),
    path('programacion/planes/<int:plan_id>/', views.PlanFormView.as_view(), name='plan_editar'),
    path('programacion/masiva/', views.ProgramacionMasivaView.as_view(), name='masiva'),
    path('programacion/nueva/', views.OrdenPuntualView.as_view(), name='orden_puntual'),
    path('programacion/generar/', views.GenerarProgramacionView.as_view(), name='generar'),
    path('programacion/orden/<int:orden_id>/', views.OrdenDetalleView.as_view(), name='orden'),
    path('mi-agenda/', views.MiAgendaView.as_view(), name='mi_agenda'),
]
