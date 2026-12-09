"""Mixins para restringir vistas por rol."""
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import redirect

from .models import ROLES_DEFINEN_FRECUENCIA, ROLES_GESTION, ROLES_PROGRAMAN, Rol


class RolRequiredMixin(LoginRequiredMixin):
    """Permite solo los roles de `roles_permitidos`; al resto lo manda a su inicio."""
    roles_permitidos = ()

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if getattr(request.user, 'rol', None) not in self.roles_permitidos:
            return redirect(request.user.pagina_inicio())
        return super().dispatch(request, *args, **kwargs)


class TecnicoRequiredMixin(RolRequiredMixin):
    """Solo técnicos (ejecutan en campo)."""
    roles_permitidos = (Rol.TECNICO,)


class ProgramadorRequiredMixin(RolRequiredMixin):
    """Coordinador o coordinador transversal: programan y asignan técnicos."""
    roles_permitidos = ROLES_PROGRAMAN


class FrecuenciasRequiredMixin(RolRequiredMixin):
    """Jefe o coordinador transversal: definen frecuencias obligatorias."""
    roles_permitidos = ROLES_DEFINEN_FRECUENCIA


class GestionRequiredMixin(RolRequiredMixin):
    """Coordinador, coordinador transversal o jefe: consultan calendario, cumplimiento y reportes."""
    roles_permitidos = ROLES_GESTION
