from django import template
from django.utils.html import format_html

from firmas import services

register = template.Library()


@register.simple_tag(takes_context=True)
def aviso_firma(context):
    """Aviso junto al botón de finalizar: si se firma solo o si antes habrá que registrar la firma."""
    user = context['request'].user
    if not services.ha_aceptado(user) or services.dibujo_vigente(user) is None:
        return format_html('<p class="small text-muted text-center mb-2">{}</p>',
                           'Al finalizar, te pediremos registrar tu firma.')
    return format_html('<p class="small text-muted text-center mb-2">Al finalizar, firmas este informe como {}.</p>',
                       user.nombre_visible)
