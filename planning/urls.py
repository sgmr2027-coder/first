from django.urls import path

from . import views

app_name = 'planning'

urlpatterns = [
    path('programacion/', views.CalendarioView.as_view(), name='calendario'),
    path('programacion/generar/', views.GenerarProgramacionView.as_view(), name='generar'),
    path('programacion/orden/<int:orden_id>/', views.OrdenDetalleView.as_view(), name='orden'),
    path('mi-agenda/', views.MiAgendaView.as_view(), name='mi_agenda'),
]
