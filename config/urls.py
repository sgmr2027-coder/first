"""
URL configuration for SGMR.
"""
from django.contrib import admin
from django.shortcuts import redirect
from django.templatetags.static import static
from django.urls import path, include

urlpatterns = [
    # Navegadores y el admin piden /favicon.ico directamente.
    path('favicon.ico', lambda request: redirect(static('icons/favicon.ico'), permanent=True)),
    path('admin/', admin.site.urls),
    path('', include('users.urls')),
    path('', include('inventory.urls')),
    path('', include('operations.urls')),
    path('', include('analytics.urls')),
    path('', include('planning.urls')),
]
