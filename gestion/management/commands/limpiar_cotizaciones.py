import datetime

from django.core.management.base import BaseCommand
from django.utils import timezone

from gestion.models import Ventas


class Command(BaseCommand):
    help = 'Borra las ventas en estatus "cotizacion" con más de N días (15 por defecto).'

    def add_arguments(self, parser):
        parser.add_argument('--dias', type=int, default=15)
        parser.add_argument('--simular', action='store_true',
                            help='Solo muestra cuántas se borrarían, sin borrar.')

    def handle(self, *args, dias, simular, **options):
        limite = timezone.localdate() - datetime.timedelta(days=dias)
        vencidas = Ventas.objects.filter(estatus='cotizacion', fecha_venta__lt=limite)
        total = vencidas.count()

        if simular:
            self.stdout.write(f'Se borrarían {total} cotización(es) anteriores al {limite}.')
            return

        vencidas.delete()
        self.stdout.write(self.style.SUCCESS(
            f'Se borraron {total} cotización(es) anteriores al {limite}.'))
