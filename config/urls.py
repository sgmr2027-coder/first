"""
URL configuration for SIGMA.
"""
from django.contrib import admin
from django.shortcuts import redirect
from django.templatetags.static import static
from django.urls import path, include

admin.site.site_header = 'SIGMA · Administración'
admin.site.site_title = 'SIGMA'
admin.site.index_title = 'Mantenimiento Olímpica'

urlpatterns = [
    # Navegadores y el admin piden /favicon.ico directamente.
    path('favicon.ico', lambda request: redirect(static('icons/favicon.ico'), permanent=True), name='favicon'),
    path('admin/', admin.site.urls),
    path('', include('users.urls')),
    path('', include('inventory.urls')),
    path('', include('operations.urls')),
    path('', include('analytics.urls')),
    path('', include('planning.urls')),
    path('', include('transportes.urls')),
    path('', include('servicios.urls')),
    path('', include('firmas.urls')),
    path('', include('correctivos.urls')),
    path('', include('verificaciones.urls')),
]
