from django.contrib.auth import login
from django.http import JsonResponse
from django.shortcuts import redirect, render, resolve_url
from django.views import View

from .forms import LoginForm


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
