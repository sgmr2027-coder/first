from django.core.management.base import BaseCommand

from planning.services import HORIZONTE_DIAS_DEFECTO, generar_ordenes
from servicios import services as servicios


class Command(BaseCommand):
    help = 'Genera las órdenes preventivas de los planes activos (idempotente). Ideal para un cron diario.'

    def add_arguments(self, parser):
        parser.add_argument('--dias', type=int, default=HORIZONTE_DIAS_DEFECTO,
                            help='Horizonte en días (por defecto 90).')

    def handle(self, *args, **opts):
        n = generar_ordenes(dias=opts['dias'])
        self.stdout.write(self.style.SUCCESS(f'{n} órdenes preventivas nuevas.'))
        s = servicios.generar_ordenes(dias=opts['dias'])
        self.stdout.write(self.style.SUCCESS(f'{s} órdenes de aceite y trampas nuevas.'))
