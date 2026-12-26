# SIGMA — Sistema Integral de Gestión de Mantenimiento de Activos

> Antes llamado SGMR (Sistema de Gestión de Mantenimiento de Racks). El repositorio y la configuración
> técnica conservan el nombre `SGMR`; el nombre visible para los usuarios es **SIGMA**.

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
3. Variables de entorno: `SECRET_KEY`, `DATABASE_URL` (Supabase), `DEBUG=False`, `ALLOWED_HOSTS=.onrender.com`. Opcionales: `EXIGIR_CORREO` (por defecto `True`) y `CORREO_DOMINIO` (por defecto `olimpica.com.co`).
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
| `correctivos` | Informes técnicos de correctivos (ticket MC, aprobación y carpetas) |

## Programación de preventivos

Pasa de "registrar lo que se hizo" a **planificar lo que se debe hacer** y medir el cumplimiento.

### Roles

| Rol | Qué hace |
|---|---|
| **Técnico** | Ve *Mi agenda* y ejecuta en campo. |
| **Coordinador** (antes "Supervisor") | Programa preventivos, elige el técnico y lo cambia cuando haga falta. |
| **Jefe** | Define la **frecuencia obligatoria por tipo de equipo** (ej. racks mensual), valida el calendario (solo lectura) y ve el cumplimiento. |
| **Coordinador transversal** | Las dos funciones: programa y define frecuencias. |

Los supervisores existentes pasan automáticamente a **Coordinador** con la migración `users.0002`.
El rol de cada usuario se asigna en el admin de Django (*Usuarios*).

### Reglas

- **Frecuencia obligatoria**: si el jefe definió "racks → mensual", no se puede crear ni editar un plan de rack
  con otra frecuencia (ni desde la app ni desde el admin). Al cambiar la regla, el jefe puede ajustar de una vez
  los planes existentes que no cumplan.
- **Dos veces al mes**: regla inicial para racks y plantas (frecuencia "Dos veces al mes": el día de inicio y
  15 días después, siempre dentro del mismo mes). Los planes existentes con otra frecuencia aparecen como
  "fuera de regla" hasta que el jefe los ajuste.
- **Solo lo programado desde el 1 de enero de 2027**: hasta esa fecha el técnico puede hacer un preventivo cuando
  quiera; desde entonces solo si el equipo tiene un preventivo programado en su ventana (fecha ± tolerancia).
  Correctivos y emergencias no cambian. La fecha se cambia con la variable `PREVENTIVO_SOLO_PROGRAMADO_DESDE`.
- **Reportes → Cumplimiento por zona y por técnico** se calcula con los preventivos programados (completados vs.
  los que ya debían hacerse); sin fechas usa el mes en curso.
- **Técnico obligatorio**: el coordinador elige quién hará cada preventivo. Cambiarlo **conserva el ticket**.
- **Ticket MP-T**: consecutivo único (`MP-T000001`, …) asignado de forma atómica. Los preventivos cancelados
  o reemplazados conservan su ticket, así el consecutivo no tiene huecos.
- **Línea de tiempo**: cada acción (programar, cambiar técnico, reprogramar, cancelar, iniciar, completar,
  cambios de plan y de frecuencia) queda registrada con usuario, fecha, antes/después y motivo. No se puede
  editar ni borrar. Se ve por ticket, por plan y en *Programación → Línea de tiempo* (con filtros).

### Pantallas (menú *Programación*)

- *Cumplimiento*: dashboard ejecutivo con tasa de cumplimiento, avance, puntualidad, vencidos, reprogramados,
  tendencia de 6 meses y desglose **por zona, por técnico y por tipo de equipo** (meta 95 %).
- *Calendario*: vista mensual con filtros, búsqueda por ticket y "+" en cada día para programar.
- *Planes recurrentes*, *Programación masiva* (respeta la regla del jefe y reparte tiendas en días hábiles),
  *Preventivo puntual*, *Frecuencias obligatorias* y *Línea de tiempo*.

**Cómo se mide el cumplimiento:** completados ÷ preventivos que ya pasaron su fecha límite (o ya se completaron),
para no castigar lo que aún está en plazo. Avance = completados ÷ todo lo programado del periodo.

`build.sh` ejecuta `python manage.py generar_programacion` en cada deploy para extender los planes
existentes a 90 días. Datos de prueba en local (solo `DEBUG=True`): `python manage.py datos_demo`.

## Registro de equipos

Cualquier usuario (técnico, coordinador, jefe) registra equipos en **Equipos → Registrar equipo**
(`/equipos/registrar/`). El formulario cambia según el tipo:

- **Rack:** tienda, código QR, marca, modelo, serial (opcional), refrigerante, ubicación y cantidad de
  compresores de media y baja, con modelo y serial de cada compresor.
- **Planta eléctrica:** tienda, código QR, marca, modelo, serial y capacidad (kVA), todos obligatorios, y ubicación.

Estandarización (`inventory/normalizacion.py`):

- Código, marca, modelo y seriales se guardan en **MAYÚSCULAS** y sin espacios sobrantes.
- El refrigerante se elige de una lista estándar (R-404A, R-744…); escrituras como `r404a` se llevan a `R-404A`.
- La marca se elige del **listado de marcas**, que administran los coordinadores en `/equipos/marcas/`.

No se pueden repetir equipos:

- El código QR es único entre racks y plantas, sin importar guiones, espacios o mayúsculas.
- No se repite un serial de la misma marca ni el serial de un compresor.
- Sin serial, la misma tienda, marca, modelo y ubicación se toma como el mismo equipo.

La migración `inventory.0007` estandarizó los datos existentes y armó el listado inicial de marcas.

## Transportes (fase 1)

Digitaliza las planillas de ruta de los técnicos y los vales de transporte de los coordinadores.
Por ahora es un piloto: solo lo ven el **Coordinador transversal** y el **Jefe**, que aprueba sus vales (`TRANSPORTES_ROLES_PILOTO`, lista de roles separada por comas). Con `TRANSPORTES_ACTIVO=True` se abre a todos los roles.

- **Técnico** registra cada parada al llegar (ruta solo ida). La primera del día va en $ 0; desde la segunda cobra el trayecto. Tickets `MC` (a mano) o `MP-T` (debe existir en SIGMA); los `MP-C` se bloquean. Las aprueba un **coordinador**.
- **Coordinador / transversal** registra vales (fecha, establecimiento, ticket o motivo, valor). Los aprueba el **Jefe**, que no registra vales.
- El valor en letras ("Diez mil pesos COP (moneda legal colombiana)") se ve al digitar y lo calcula el servidor al guardar.
- Se puede registrar hasta 3 días atrás. Después de enviar no se edita: el aprobador aprueba (puede ajustar el valor con motivo), **devuelve con un comentario** para que se corrija y reenvíe, o rechaza (final).
- Cada registro tiene su línea de tiempo; el técnico no la ve.
- El rol **Planeación** solo entra a Transportes (consulta). El consolidado con Excel y PDF es la fase 2.

## Correctivos

El técnico llena en **Correctivos** (o desde la ficha del equipo) el informe técnico con su ticket `MC` y 6 números;
el primero es el de la zona del punto de venta (se define en *Equipos → Zonas*). Al finalizar lo firma y queda
en revisión: el coordinador encargado lo devuelve con un motivo, o lo aprueba respondiendo si el equipo es USE y si
afecta el SGEn. Según eso queda en la carpeta **USE**, **SGEn** o **General**. El jefe firma después, y se descargan
uno por uno o en un ZIP con esas carpetas. Requisitos en `docs/prd-correctivos.md`.

## Zonas y correo

En *Equipos → Zonas* cada zona pertenece a un distrito y puede tener subzonas (COSTA 1 - SUR: Sur-CEDI y Sur-PDV), que
heredan su distrito. Las tiendas van en zonas sin subzonas; al filtrar por la principal salen las de todas sus subzonas.
Todos los usuarios menos los técnicos registran su correo corporativo en
*Mi correo* antes de usar SIGMA (el contratista, el de su empresa).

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
