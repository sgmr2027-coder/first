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
**Solo los supervisores programan**; los técnicos ven su agenda y ejecutan.

- **Ticket MP-T**: cada preventivo programado recibe un consecutivo único (`MP-T000001`, `MP-T000002`, …)
  asignado de forma atómica (nunca se repite, ni con dos supervisores programando a la vez). Los preventivos
  que se cancelan o se reemplazan al cambiar un plan **conservan su ticket** como cancelados, así el
  consecutivo no tiene huecos sin explicación. El ticket aparece en el calendario, la agenda y los PDF.
- **Supervisor** → menú *Programación*:
  - *Calendario*: vista mensual con filtros (técnico, zona, tipo), KPIs de cumplimiento y puntualidad,
    vencidos, búsqueda por ticket y "+" en cada día para programar.
  - *Planes recurrentes*: un plan por equipo (frecuencia semanal → anual, primera fecha, tolerancia,
    técnico o automático según *Asignaciones de preventivos*). Al crearlo se programan los próximos 90 días.
    Al editar la frecuencia/fecha/técnico, los preventivos futuros no tocados se reemplazan.
  - *Programación masiva*: crea planes para todos los equipos sin plan de una zona/tienda/tipo,
    repartiendo las tiendas en N días hábiles (los equipos de una tienda caen el mismo día).
  - *Preventivo puntual*: uno solo, en una fecha concreta.
  - Por orden: reprogramar (con motivo), reasignar técnico o cancelar; todo queda en la bitácora.
- **Técnico** → *Mi agenda*: en curso, vencidos, hoy y próximos 14 días.
- **Enlace automático con el trabajo de campo**: iniciar un *Preventivo* en un rack (o una revisión de
  planta) pone el ticket *En ejecución* y al cerrar queda *Completado* con su reporte.
- Un preventivo está **Vencido** si pasa su fecha límite (fecha + tolerancia) sin completarse.

`build.sh` ejecuta `python manage.py generar_programacion` en cada deploy para extender los planes
existentes a 90 días (no crea planes nuevos). Datos de prueba en local (solo `DEBUG=True`):
`python manage.py datos_demo`.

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
