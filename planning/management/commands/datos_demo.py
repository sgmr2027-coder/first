"""
Carga datos de demostración para probar la programación en LOCAL.
Solo funciona con DEBUG=True.

    python manage.py datos_demo

Usuarios creados (contraseña: demo12345):
    demo_coordinador   (Coordinador: programa y asigna técnicos)
    demo_jefe          (Jefe: define frecuencias, ve calendario y cumplimiento)
    demo_transversal   (Coordinador transversal: ambas funciones)
    demo_tecnico / demo_tecnico2 (Técnicos)
"""
import random
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from inventory.models import AsignacionTecnico, Especialidad, PlantaElectrica, Rack, Tienda, Zona
from planning import services
from planning.models import EstadoOrden, Frecuencia, OrdenPreventiva, PlanMantenimiento, PoliticaFrecuencia
from users.models import Rol

PASSWORD_DEMO = 'demo12345'


class Command(BaseCommand):
    help = 'Crea tiendas, equipos, técnicos y planes de demostración (solo DEBUG).'

    def handle(self, *args, **o):
        if not settings.DEBUG:
            raise CommandError('datos_demo solo se puede usar con DEBUG=True.')
        User = get_user_model()
        def usuario(username, rol, nombre, apellido, **extra):
            u, _ = User.objects.update_or_create(username=username, defaults={
                'rol': rol, 'first_name': nombre, 'last_name': apellido, **extra})
            u.set_password(PASSWORD_DEMO); u.save()
            return u
        sup = usuario('demo_coordinador', Rol.COORDINADOR, 'Sofía', 'Coordinadora', is_staff=True, is_superuser=True)
        jefe = usuario('demo_jefe', Rol.JEFE, 'Javier', 'Jefe')
        usuario('demo_transversal', Rol.COORDINADOR_TRANSVERSAL, 'Teresa', 'Transversal')
        for tipo in ('rack', 'planta'):
            PoliticaFrecuencia.objects.update_or_create(
                tipo_equipo=tipo, defaults={'frecuencia': Frecuencia.DOS_POR_MES, 'actualizada_por': jefe})
        tec, _ = User.objects.get_or_create(username='demo_tecnico', defaults={
            'rol': Rol.TECNICO, 'first_name': 'Carlos', 'last_name': 'Técnico'})
        tec.set_password(PASSWORD_DEMO); tec.save()
        tec2, _ = User.objects.get_or_create(username='demo_tecnico2', defaults={
            'rol': Rol.TECNICO, 'first_name': 'Luisa', 'last_name': 'Técnica'})
        tec2.set_password(PASSWORD_DEMO); tec2.save()

        norte, _ = Zona.objects.get_or_create(nombre='Caribe Norte')
        sur, _ = Zona.objects.get_or_create(nombre='Caribe Sur')
        rnd = random.Random(7)
        hoy = timezone.localdate()
        inicio = hoy.replace(day=1) - timedelta(days=30)
        for i in range(1, 13):
            zona = norte if i <= 6 else sur
            tienda, _ = Tienda.objects.get_or_create(codigo=f'DEMO{i:02d}', defaults={'nombre': f'Olímpica Demo {i:02d}', 'zona': zona})
            rack, _ = Rack.objects.get_or_create(id_qr=f'RACK-D{i:02d}', defaults={'tienda': tienda, 'compresores_media': 2, 'compresores_baja': 1})
            tecnico = tec if i % 2 else tec2
            AsignacionTecnico.objects.get_or_create(tecnico=tecnico, tienda=tienda, especialidad=Especialidad.RACKS)
            if not rack.planes.exists():
                PlanMantenimiento.objects.create(rack=rack, frecuencia=Frecuencia.DOS_POR_MES, creado_por=sup, tecnico=tecnico,
                                                 fecha_inicio=inicio + timedelta(days=rnd.randint(0, 25)))
            if i % 3 == 0:
                planta, _ = PlantaElectrica.objects.get_or_create(id_qr=f'PL-D{i:02d}', defaults={'tienda': tienda})
                AsignacionTecnico.objects.get_or_create(tecnico=tec, tienda=tienda, especialidad=Especialidad.PLANTAS)
                if not planta.planes.exists():
                    PlanMantenimiento.objects.create(planta=planta, frecuencia=Frecuencia.DOS_POR_MES, creado_por=sup, tecnico=tec,
                                                     fecha_inicio=inicio + timedelta(days=rnd.randint(0, 25)))

        # Genera desde el inicio (incluye el mes pasado para ver vencidas/completadas).
        services.generar_ordenes(dias=120, hoy=inicio)
        for orden in OrdenPreventiva.objects.filter(fecha_programada__lt=hoy, estado=EstadoOrden.PROGRAMADA):
            if rnd.random() < 0.7:
                orden.estado = EstadoOrden.COMPLETADA
                orden.completada_en = timezone.make_aware(
                    timezone.datetime.combine(orden.fecha_programada + timedelta(days=rnd.randint(0, 5)), timezone.datetime.min.time())
                ) + timedelta(hours=10)
                orden.save()
        self.stdout.write(self.style.SUCCESS(
            'Datos demo listos. Usuarios: demo_coordinador, demo_jefe, demo_transversal, demo_tecnico '
            '(contraseña en este archivo).'))
