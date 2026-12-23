"""¿Quién puede ver y hacer qué con los servicios? Único punto de verdad.

- Jefe y coordinador transversal: programan y administran; ven todo.
- Coordinador de zona: solo consulta, y solo las tiendas de sus zonas.
- Técnico: ve y ejecuta lo asignado a él.
- Contratista: ve y ejecuta lo asignado a su empresa (activa); nada más en SIGMA.
- Planeación: sin acceso.
"""
from users.models import Rol
from users.zonas import limitar_a_zonas

from .models import OrdenServicio


def puede_programar(usuario):
    return getattr(usuario, 'puede_programar_servicios', False)


def empresa_de(usuario):
    """La empresa del contratista si está activa y reporta en SIGMA (usuario activo), o None."""
    if getattr(usuario, 'rol', None) != Rol.CONTRATISTA or not (usuario.activo and usuario.is_active):
        return None
    empresa = usuario.empresa
    return empresa if empresa is not None and empresa.activo and empresa.reporta_en_sigma else None


def ordenes_visibles(usuario):
    rol = getattr(usuario, 'rol', None)
    qs = OrdenServicio.objects.all()
    if rol in (Rol.COORDINADOR_TRANSVERSAL, Rol.JEFE, Rol.COORDINADOR):
        return limitar_a_zonas(qs, usuario)
    if rol == Rol.TECNICO:
        return qs.filter(tecnico=usuario)
    if rol == Rol.CONTRATISTA:
        empresa = empresa_de(usuario)
        return qs.filter(empresa=empresa) if empresa else qs.none()
    return qs.none()


def ordenes_ejecutables(usuario):
    """Las que este usuario puede iniciar y diligenciar."""
    if getattr(usuario, 'rol', None) in (Rol.TECNICO, Rol.CONTRATISTA):
        return ordenes_visibles(usuario)
    return OrdenServicio.objects.none()
