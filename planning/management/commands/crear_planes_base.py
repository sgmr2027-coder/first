"""
Crea un plan preventivo para cada rack y planta activos que aún no tengan uno.

Las fechas de inicio se reparten entre los días hábiles del mes para no
concentrar todos los preventivos el mismo día (carga balanceada por técnico).

Ejemplo:
    python manage.py crear_planes_base --inicio 2027-01-04 --frecuencia-racks mensual
"""
from datetime import date, datetime, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from inventory.models import PlantaElectrica, Rack
from planning.models import Frecuencia, PlanMantenimiento
from planning.services import generar_ordenes


def _dias_habiles(desde, cantidad):
    dias, d = [], desde
    while len(dias) < cantidad:
        if d.weekday() < 5:  # lunes a viernes
            dias.append(d)
        d += timedelta(days=1)
    return dias


class Command(BaseCommand):
    help = 'Crea planes preventivos base para los equipos activos que no tengan plan.'

    def add_arguments(self, parser):
        parser.add_argument('--inicio', help='Fecha base AAAA-MM-DD (por defecto: próximo lunes).')
        parser.add_argument('--frecuencia-racks', default=Frecuencia.MENSUAL, choices=Frecuencia.values)
        parser.add_argument('--frecuencia-plantas', default=Frecuencia.MENSUAL, choices=Frecuencia.values)
        parser.add_argument('--dias-reparto', type=int, default=20,
                            help='Entre cuántos días hábiles se reparten las fechas de inicio (por defecto 20).')
        parser.add_argument('--dry-run', action='store_true', help='Solo muestra qué haría.')

    def handle(self, *args, **o):
        if o['inicio']:
            try:
                base = datetime.strptime(o['inicio'], '%Y-%m-%d').date()
            except ValueError:
                raise CommandError('--inicio debe tener formato AAAA-MM-DD')
        else:
            hoy = date.today()
            base = hoy + timedelta(days=(7 - hoy.weekday()) % 7 or 7)

        slots = _dias_habiles(base, max(o['dias_reparto'], 1))
        racks = list(Rack.objects.filter(activo=True, planes__isnull=True).select_related('tienda').order_by('tienda__nombre'))
        plantas = list(PlantaElectrica.objects.filter(activo=True, planes__isnull=True).select_related('tienda').order_by('tienda__nombre'))

        planes = []
        # Se agrupa por tienda: todos los equipos de una tienda caen el mismo día
        # (un solo desplazamiento del técnico).
        dia_por_tienda = {}
        for equipo in racks + plantas:
            if equipo.tienda_id not in dia_por_tienda:
                dia_por_tienda[equipo.tienda_id] = slots[len(dia_por_tienda) % len(slots)]
            es_rack = isinstance(equipo, Rack)
            planes.append(PlanMantenimiento(
                rack=equipo if es_rack else None,
                planta=None if es_rack else equipo,
                frecuencia=o['frecuencia_racks'] if es_rack else o['frecuencia_plantas'],
                fecha_inicio=dia_por_tienda[equipo.tienda_id],
            ))

        self.stdout.write(f'{len(racks)} racks y {len(plantas)} plantas sin plan → {len(planes)} planes nuevos.')
        if o['dry_run'] or not planes:
            return
        with transaction.atomic():
            PlanMantenimiento.objects.bulk_create(planes)
        n = generar_ordenes()
        self.stdout.write(self.style.SUCCESS(f'Planes creados. {n} órdenes programadas (90 días).'))
