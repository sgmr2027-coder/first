from django import template
from django.utils.html import format_html

from firmas import services

register = template.Library()


@register.simple_tag(takes_context=True)
def aviso_firma(context):
    """Aviso junto al botón de finalizar; solo si al cerrar de verdad quedará firmado."""
    user = context['request'].user
    if not services.ha_aceptado(user):
        return ''
    return format_html('<p class="small text-muted text-center mb-2">Al finalizar, firmas este informe como {}.</p>',
                       user.nombre_visible)
