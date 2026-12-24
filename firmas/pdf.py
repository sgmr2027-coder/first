def disposicion(request, nombre):
    """Content-Disposition de un PDF: se ve en el navegador; con ?descargar=1 se baja."""
    modo = 'attachment' if request.GET.get('descargar') == '1' else 'inline'
    return f'{modo}; filename="{nombre}"'
