from django import template

register = template.Library()


@register.filter
def pesos(valor):
    """12500 → '$ 12.500'."""
    try:
        return '$ ' + f'{int(valor):,}'.replace(',', '.')
    except (TypeError, ValueError):
        return '—'
