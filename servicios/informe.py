"""Arma el informe de una orden (pantalla y PDF) y lo guarda."""
from .forms import CompresorForm, GeneralForm, TrampaInformeForm
from .models import TipoServicio

_NUMEROS = ('cantidad_retirada', 'cantidad_cargada', 'presion_succion', 'presion_descarga', 'amperaje', 'volumen')


def compresores_de(item):
    """[(número, placa)] del rack del ítem. Requiere prefetch de rack__detalles_compresores."""
    rack = item.rack
    detalles = {c.numero: c for c in rack.detalles_compresores.all()}
    media = rack.compresores_media or 0
    salida = []
    for n in range(1, max(rack.total_compresores, 1) + 1):
        c = detalles.get(n)
        salida.append((n, {
            'temperatura': c.get_temperatura_display() if c else ('Media Temperatura' if n <= media else 'Baja Temperatura'),
            'modelo': c.modelo if c else '',
            'serie': c.serie if c else '',
        }))
    return salida


def items_de(orden):
    return list(orden.items.select_related('rack', 'trampa').prefetch_related('rack__detalles_compresores')
                .order_by('pk'))


class Bloque:
    """Un ítem de la visita con sus formularios (uno por compresor, o uno por trampa)."""

    def __init__(self, item, data=None):
        self.item = item
        self.es_aceite = item.rack_id is not None
        self.compresores = []
        self.forma = None
        if self.es_aceite:
            guardados = item.datos.get('compresores', {})
            for n, placa in compresores_de(item):
                forma = CompresorForm(data, prefix=f'i{item.pk}c{n}', initial=guardados.get(str(n), {}))
                self.compresores.append({'numero': n, 'placa': placa, 'forma': forma})
        else:
            self.forma = TrampaInformeForm(data, prefix=f'i{item.pk}', initial={
                **item.datos, 'motivo': item.motivo, 'hecho': {True: 'si', False: 'no'}.get(item.hecho, '')})

    @property
    def formas(self):
        return [c['forma'] for c in self.compresores] if self.es_aceite else [self.forma]

    @property
    def con_errores(self):
        return any(f.is_bound and f.errors for f in self.formas)

    @property
    def resultado(self):
        """True hecho, False no hecho, None sin decidir."""
        return self.item.hecho

    def guardar(self):
        """Guarda todo lo legible (aun con errores) y deduce si el ítem se hizo."""
        item = self.item
        if self.es_aceite:
            guardados = item.datos.get('compresores', {})
            nuevos = {}
            for c in self.compresores:
                datos = c['forma'].limpios(guardados.get(str(c['numero']), {}))
                datos['placa'] = c['placa']
                nuevos[str(c['numero'])] = datos
            item.datos = {'compresores': nuevos}
            cambios = [d.get('cambio') for d in nuevos.values()]
            if 'si' in cambios:
                item.hecho, item.motivo = True, ''
            elif all(c == 'no' for c in cambios):
                item.hecho = False
                motivos = list(dict.fromkeys(d.get('motivo', '') for d in nuevos.values() if d.get('motivo')))
                item.motivo = '; '.join(motivos)[:300]
            else:
                item.hecho, item.motivo = None, ''
        else:
            datos = self.forma.limpios({**item.datos, 'motivo': item.motivo,
                                        'hecho': {True: 'si', False: 'no'}.get(item.hecho, '')})
            item.hecho = {'si': True, 'no': False}.get(datos.pop('hecho', ''))
            item.motivo = datos.pop('motivo', '')
            item.datos = datos
        item.save(update_fields=['hecho', 'motivo', 'datos'])


def general_de(orden, usuario=None, data=None):
    initial = {
        'ejecutado_por': orden.ejecutado_por or (usuario.nombre_visible if usuario else ''),
        'observaciones': orden.observaciones, **orden.datos,
    }
    return GeneralForm(data, tipo=orden.tipo, initial=initial, prefix='g')


def guardar_general(orden, forma):
    datos = forma.limpios({'ejecutado_por': orden.ejecutado_por, 'observaciones': orden.observaciones,
                           **orden.datos})
    orden.ejecutado_por = datos.pop('ejecutado_por', '')
    orden.observaciones = datos.pop('observaciones', '')
    orden.datos = datos


# ─────────────────────────────────────────────────────────────────────────────
# PDF: los valores ya en texto. xhtml2pdf colapsa las celdas vacías: siempre va una raya.
# ─────────────────────────────────────────────────────────────────────────────

def _texto(forma_cls, datos, nombre):
    valor = datos.get(nombre)
    if valor in (None, ''):
        return '—'
    campo = forma_cls.base_fields[nombre]
    if nombre in _NUMEROS:
        return f'{valor:.2f}'.rstrip('0').rstrip('.')
    opciones = getattr(campo, 'choices', None)
    return dict(opciones).get(valor, valor) if opciones else valor


def filas_pdf(orden):
    filas = []
    for item in items_de(orden):
        fila = {'item': item, 'equipo': item.equipo, 'motivo': item.motivo or '—',
                'resultado': {True: 'Realizado', False: 'No realizado'}.get(item.hecho, 'Pendiente')}
        if orden.tipo == TipoServicio.ACEITE:
            guardados = item.datos.get('compresores', {})
            # Una orden cerrada muestra lo que se guardó; si no, los compresores actuales del rack.
            if orden.completada and guardados:
                lista = [(int(n), d.get('placa', {})) for n, d in guardados.items()]
            else:
                lista = compresores_de(item)
            fila['compresores'] = []
            for n, placa in sorted(lista, key=lambda x: x[0]):
                datos = guardados.get(str(n), {})
                valores = {c: _texto(CompresorForm, datos, c) for c in CompresorForm.base_fields}
                fila['compresores'].append({
                    'numero': n, 'temperatura': placa.get('temperatura') or '—',
                    'modelo': placa.get('modelo') or '—', 'serie': placa.get('serie') or '—', **valores,
                })
        else:
            fila['datos'] = {c: _texto(TrampaInformeForm, item.datos, c) for c in TrampaInformeForm.base_fields}
        filas.append(fila)
    return filas
