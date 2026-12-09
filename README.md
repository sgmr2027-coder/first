# SGMR — Sistema de Gestión de Mantenimiento de Racks

Aplicación web **móvil-first** para técnicos de refrigeración: registro en tiempo real de mantenimientos, trazabilidad y cálculo de MTTR.

## Requisitos

- Python 3.10+
- PostgreSQL (Supabase recomendado)
- Navegador con soporte de cámara (HTTPS en producción)

## Instalación

```bash
cd sgmr
python -m venv .venv
.venv\Scripts\activate   # Windows
# source .venv/bin/activate   # Linux/macOS
pip install -r requirements.txt
cp .env.example .env
# Editar .env con SECRET_KEY y DATABASE_URL (Supabase)
```

## Base de datos

```bash
python manage.py migrate
python manage.py createsuperuser
```

Crear al menos una **Tienda** y un **Rack** con `id_qr` único en el admin (`/admin/`). El QR del rack debe contener ese `id_qr` (texto plano o URL con el ID).

## Ejecución local

```bash
python manage.py runserver
```

- Login: http://127.0.0.1:8000/
- Escáner: tras login se redirige a `/scanner/`
- Reportes: `/reportes/`

## Despliegue en Render

1. Repositorio en GitHub con este proyecto.
2. En Render: New → Web Service, conectar el repo.
3. Variables de entorno: `SECRET_KEY`, `DATABASE_URL` (Supabase), `DEBUG=False`, `ALLOWED_HOSTS=.onrender.com`.
4. Build: `pip install -r requirements.txt`
5. Start: `gunicorn config.wsgi`
6. La cámara en móvil requiere **HTTPS**; Render lo proporciona.

## Estructura de apps

| App        | Uso                                              |
|-----------|---------------------------------------------------|
| `users`   | Perfiles (Técnico/Supervisor), login, solo activos |
| `inventory` | Racks, tiendas, API por ID QR                    |
| `operations` | Cronómetro, check-in/check-out, bitácora        |
| `analytics`  | Reportes y MTTR                                 |
| `planning`   | Programación de preventivos (planes, calendario, agenda) |

## Programación de preventivos

Pasa de "registrar lo que se hizo" a **planificar lo que se debe hacer** y medir el cumplimiento.

- **Plan de mantenimiento** (por rack o planta): frecuencia (semanal → anual), fecha de inicio,
  tolerancia en días y técnico opcional. Si no se indica técnico se usa el de *Asignaciones de preventivos*.
- **Orden preventiva**: cada fecha del plan en el calendario. Estados: Programada → En ejecución →
  Completada (o Cancelada). Es **Vencida** si pasa la fecha límite (fecha + tolerancia) sin completarse.
- **Enlace automático con el trabajo de campo**: cuando el técnico inicia un *Preventivo* en un rack
  (o una revisión de planta) la orden pasa a *En ejecución*, y al cerrar queda *Completada* con su reporte.
- **Supervisor** → `/programacion/`: calendario mensual con filtros (técnico, zona, tipo), KPIs de
  cumplimiento y puntualidad, lista de vencidas y acciones por orden (reprogramar con motivo, reasignar, cancelar).
- **Técnico** → `/mi-agenda/`: en curso, vencidas, hoy y próximos 14 días, con botón para iniciar.

Puesta en marcha:

```bash
python manage.py migrate
# Crea un plan mensual para cada rack/planta activo sin plan, repartiendo las tiendas en 20 días hábiles
python manage.py crear_planes_base --inicio 2027-01-04
# Genera las órdenes de los próximos 90 días (idempotente; build.sh lo corre en cada deploy)
python manage.py generar_programacion
```

Los planes se ajustan en el admin (`/admin/planning/planmantenimiento/`); al cambiar la frecuencia o la
fecha de inicio se reprograman solas las órdenes futuras no tocadas. Recomendado: un **Cron Job** diario
en Render con `python manage.py generar_programacion`.

Datos de prueba en local (solo `DEBUG=True`): `python manage.py datos_demo`.

## Pruebas

```bash
python manage.py test --settings=config.test_settings
```

## Flujo del técnico

1. **Login** → solo técnicos activos.
2. **Escanear QR** del rack (cámara).
3. **Ficha técnica** → elegir Preventivo / Correctivo / Emergencia → inicia cronómetro.
4. **Parámetros de entrada** (presiones, temperaturas, set-points, amperajes).
5. **Cierre**: observaciones + parámetros finales → **Finalizar** (graba `hora_fin`, bloquea registro).

Si el técnico tiene una tarea abierta en otro rack, no puede iniciar otra hasta cerrarla.

## Licencia

Uso interno.
