from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import JsonResponse
from django.shortcuts import redirect, render, resolve_url
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View

from . import correo
from .forms import CorreoForm, LoginForm
from .models import Rol


class LoginView(View):
    """Solo usuarios activos pueden ingresar. Cada rol entra a su pantalla de inicio."""
    def get(self, request):
        if request.user.is_authenticated:
            return redirect(request.user.pagina_inicio())
        return render(request, 'users/login.html', {'form': LoginForm()})

    def post(self, request):
        form = LoginForm(request.POST, request=request)
        if form.is_valid():
            user = form.cleaned_data['user']
            login(request, user, backend='django.contrib.auth.backends.ModelBackend')
            if request.headers.get('X-Sigma-Ingreso') == '1':
                # La pantalla de ingreso muestra el arranque y luego va a esta dirección.
                return JsonResponse({'url': resolve_url(user.pagina_inicio())})
            return redirect(user.pagina_inicio())
        return render(request, 'users/login.html', {'form': form})


class CorreoView(LoginRequiredMixin, View):
    """Registrar o cambiar el correo propio (a los técnicos no se les pide)."""

    def get(self, request):
        if not correo.requiere(request.user):
            return redirect(request.user.pagina_inicio())
        return self._render(request, CorreoForm(request.user, initial={'correo': request.user.email}))

    def post(self, request):
        if not correo.requiere(request.user):
            return redirect(request.user.pagina_inicio())
        form = CorreoForm(request.user, request.POST)
        if not form.is_valid():
            return self._render(request, form)
        request.user.email = form.cleaned_data['correo']
        request.user.save(update_fields=['email'])
        messages.success(request, f'Correo guardado: {request.user.email}.')
        destino = request.POST.get('next', '')
        if not url_has_allowed_host_and_scheme(destino, allowed_hosts={request.get_host()},
                                               require_https=request.is_secure()):
            destino = request.user.pagina_inicio()
        return redirect(destino)

    def _render(self, request, form):
        return render(request, 'users/correo.html', {
            'form': form,
            'contratista': request.user.rol == Rol.CONTRATISTA,
            'dominio': settings.CORREO_DOMINIO,
            'next': request.POST.get('next', request.GET.get('next', '')),
        })
