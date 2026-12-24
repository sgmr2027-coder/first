# Firmas de informes, aceptación de datos, subzonas del Sur y listado

Fecha: 2026-12-24. Estado: aprobado por el usuario.

## Por qué
Los informes salen con tres recuadros de firma vacíos. Deben quedar firmados por quien hizo el trabajo, el
coordinador encargado de la zona de la tienda y el jefe, con soporte legal en Colombia.

## Decisiones del usuario
- Coordinador y jefe **revisan y firman** (uno o varios), con su contraseña. No se estampan solas.
- No crear una política nueva: apoyarse en la publicada por Olímpica S.A.
- Sur-CEDI (8001, 8005, 8024, 8029, 7018, 8045) a cargo del coordinador transversal; Sur-PDV, el resto del Sur.
- Listado: icono en vez de botón, vista previa con «Descargar», selección y descarga masiva.

## Enfoques considerados
- *Estampar las tres firmas al cerrar*: rápido, pero no prueba aprobación (Decreto 2364/2012, art. 4). Descartado.
- *Exigir la firma dibujada*: la imagen puede ser dato sensible y no se puede condicionar una actividad a
  entregarla (Decreto 1377/2013, art. 6). Por eso es opcional; la firma electrónica base es la contraseña.
- *ZIP en el servidor*: con muchos informes pasa del límite de tiempo del servidor. Se arma en el navegador.

## Fuera de alcance
Firma digital certificada, firmar informes de contratistas con aplicación propia (no tienen informe en SIGMA),
trámites ante la SIC.

## Contrato interno (app `firmas`)
Registro = `RegistroActividad` ('rack'), `RegistroPlanta` ('planta'), `VisitaAires` ('aires'), `OrdenServicio` ('servicio').

Modelos
- `VersionDocumento(tipo, version, huella, texto, creada)`; único (tipo, version, huella).
- `Aceptacion(usuario PROTECT, documento PROTECT, nombre, aceptada_en, retirada_en null)`.
- `FirmaDibujada(usuario PROTECT, imagen BinaryField PNG, ancho, alto, autorizacion FK Aceptacion PROTECT, activa, creada)`;
  una activa por usuario (constraint).
- `FirmaInforme(registro_rack|registro_planta|registro_aires|orden_servicio (PROTECT, related_name='firmas', exactamente uno),
  papel ['ejecuta','coordinador','jefe'], usuario PROTECT, nombre, cargo, metodo ['sesion','contrasena'], firmada_en,
  huella, esquema, acuerdo FK VersionDocumento PROTECT, dibujo FK FirmaDibujada null PROTECT)`;
  único (registro, papel) por cada tipo. Nunca se edita ni se borra (admin de solo lectura).

`firmas/services.py`
- `ha_aceptado(usuario)`; `aceptar(usuario, tipos)`; `autoriza_dibujo(usuario)`; `guardar_dibujo(usuario, data_url)`;
  `retirar_dibujo(usuario)` (borra la imagen si ninguna firma la usa; si la usa, solo la desactiva; marca la aceptación como retirada).
- `huella(registro)`: SHA-256 de un JSON canónico leído de la base de datos: lista EXPLÍCITA de campos por tipo
  (`ESQUEMA = 1`), equipo y tienda (por su id, así corregir su nombre o código no altera nada), revisiones o ítems, y SHA-256 de cada foto.
- `coordinador_de(tienda)`: el encargado activo de la zona; si no hay, el único coordinador activo con esa zona; si no, None.
- `jefe()`: el único usuario activo con rol jefe, o None si hay cero o varios. Firma como jefe cualquier jefe activo.
- `papel_de(usuario, registro)`: papel con el que puede firmar o None.
- `firmar(registro, usuario, metodo)`: transacción con bloqueo; exige informe cerrado, aceptación vigente y papel; idempotente.
- `firmar_cierre(registro, usuario)`: igual con papel 'ejecuta' y método sesión; si no ha aceptado, no falla: queda pendiente.
- `cajas_pdf(registro)`: las tres cajas para el PDF, con `alterado` si la huella ya no coincide.
- `marcar_firmas(filas, usuario)`: para el listado; pone en cada fila `tipo_informe`, `firmas_estado` (lista de
  {papel, etiqueta, nombre, firmada, fecha}) y `puedo_firmar`, con una consulta por tipo.
- `pendientes_de(usuario)`: `{'racks': qs, 'plantas': qs, 'aires': qs, 'servicios': qs}` cerrados que le falta firmar.

Aceptación al ingresar: middleware con `settings.EXIGIR_ACEPTACION` (False en config/test_settings.py). Solo desvía
navegaciones GET; un envío en curso nunca se pierde.
