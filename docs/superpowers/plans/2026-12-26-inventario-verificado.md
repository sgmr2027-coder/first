# Plan: inventario verificado

Diseño: `docs/superpowers/specs/2026-12-26-inventario-verificado-design.md`. Todo en español, estilo del repo,
sin dependencias nuevas. Cada parte termina con sus pruebas y la suite completa en verde, y en un commit local.

## Parte 1. Equipos nuevos (app `inventory`)
- `normalizacion.oracion(valor)`: colapsa espacios, minúscula, primera letra en mayúscula («  mosTRador» → «Mostrador»).
- Base abstracta `EquipoFrio`: id_qr (único, se normaliza solo al crear), tienda PROTECT, marca, modelo, serie,
  ubicacion, conexion (`rack`|`unidad`|`autocontenida`), rack FK a Rack (PROTECT, null; sirve para rack y 1 a 1),
  defrost (`gas_caliente`|`resistencia`|`aire_forzado`), activo, registrado_por, registrado_en, clave_qr, clave_serie.
- `Nevera(EquipoFrio)`: forma (`mural`|`semimural`|`otra`), forma_otra (usa `oracion`), compresor_marca, compresor_modelo,
  compresor_rla, compresor_lra, compresor_voltaje. `ModuloNevera`: nevera, numero, medida_m, motores, vatiaje, voltaje.
- `CamaraFrigorifica(EquipoFrio)`: temperatura (`conservacion`|`congelacion`), sin autocontenida.
  `Evaporador`: camara, numero, medida_m, motores, vatiaje, voltaje.
- `clean`: rack obligatorio y de la misma tienda y clase si la conexión es rack/unidad, y vacío si autocontenida; datos del
  compresor obligatorios solo si autocontenida (se vacían en los demás casos); forma_otra obligatoria solo si «otra».
  LRA <= RLA es AVISO en pantalla, no error.
- `nombre_tipo` e `icono` como los demás («Nevera»; «Cámara frigorífica», y en listas «Cámara frigorífica · Congelación»).
- Marcas: valor nuevo `frio` en TipoEquipoMarca para neveras y cámaras.
- Registro por gestión en `registrar_equipo.html` (dos tarjetas más), con filas de módulos/evaporadores, «Copiar del 1»,
  y campos que aparecen según conexión y forma. `datalist` con las formas ya usadas.
- Ampliar: buscar_por_qr, EquiposView y su plantilla, MarcasView, admin, y correctivos (FK nevera y camara, los tres
  recorridos `('rack','planta','aire')`, `equipos_de`). NO entran en programación de preventivos.
- `RackAdmin`/borrado: no debe poder borrarse un rack con neveras conectadas (PROTECT lo cubre).

## Parte 2. Verificaciones del técnico (app nueva `verificaciones`)
- `Tanda`: nombre, inicio, limite_tecnicos, limite_aprobacion (validar orden). `TandaTienda`: tanda, tienda OneToOne.
- `Verificacion`: tienda, tipo (`rack|unidad|planta|aire|trampa|nevera|camara`), equipo_id (null si es nuevo), resultado
  (`correcto|corregir|no_esta|nuevo`), sin_placa, observacion, datos_antes / datos_tecnico / datos_finales (JSON),
  estado (`borrador|enviada|devuelta|aprobada`), tecnico, creada, enviada_en, revisada_por, revisada_en, motivo.
  Restricción única parcial: una sola abierta (no aprobada) por (tipo, equipo_id). Índice (tipo, equipo_id, estado).
- `FotoVerificacion`: verificacion, momento (`placa|equipo`, una de cada una), imagen en BD usando `operations.fotos.procesar_imagen`.
  Rutas propias de subir/ver/eliminar con el mismo JSON que usa `static/js/fotos.js` (no tocar FotoIntervencion).
- Formularios por tipo, una sola definición de campos para técnico y coordinador. Marca: lista con `datalist` y texto libre
  (el técnico puede escribir una marca que no está; se crea en el catálogo solo al aprobar). Marca, modelo y serie
  obligatorias salvo `sin_placa`. Trampas: sin placa ni marca; solo foto del equipo.
- Código de un equipo nuevo: lo sugiere SIGMA (`NEV-1544-01`, `CAM-…`, `RACK-…`, `UND-…`, `PL-…`, `AIRE-…`, `TG-…`), libre en
  inventario y en propuestas abiertas. El técnico no lo escribe; el coordinador puede cambiarlo al aprobar.
- Conexión a un rack/1 a 1 todavía propuesto en la misma tienda: se permite; al aprobar exige que ese ya esté aprobado.
- Fotos obligatorias al enviar: placa (salvo sin_placa o trampa) y equipo. Con `no_esta`, ninguna.
- Código y tienda de un equipo existente se muestran pero nunca se aceptan del POST.
- Pantallas del técnico: «Inventario de la tienda» (elige tienda; tiendas con tanda iniciada primero; lista con estado y
  avance; «Falta este equipo») y el formulario de verificación. Entrada en su menú y en la ficha de rack, planta y aires.
- Borrador y devuelta se pueden retomar; varios técnicos no pisan la propuesta de otro (mensaje con el nombre).
- Bloqueo: `verificaciones.services.pendiente_obligatoria(equipo)` es True si la tanda de su tienda ya inició y el equipo
  nunca tuvo una verificación ENVIADA (enviada_en no nulo). Se consulta al INICIAR un preventivo de rack/unidad, planta y
  visita de aires (todos los aires que entran en la visita). No bloquea: correctivos, emergencias, retomar lo ya abierto,
  ni servicios de aceite/trampas (los hacen contratistas). El mensaje enlaza a la verificación.

## Parte 3. Aprobación (gestión)
- «Por aprobar» en Equipos, limitado con `limitar_a_zonas`; contador en el menú. Detalle: antes / propuesto con
  diferencias resaltadas, fotos, aviso sin_placa, formulario editable, Aprobar y Devolver (motivo obligatorio).
- `services.aprobar` en transacción con `select_for_update`: revalida estado, duplicados de código y serie; aplica al equipo sin
  tocar id_qr ni tienda si ya existía; crea los nuevos; `no_esta` → activo=False; guarda datos_finales.
  Si el equipo cambió desde datos_antes, avisar antes de sobrescribir.
- `no_esta` se rechaza si hay un preventivo abierto en ese equipo, y si es un rack con neveras o cámaras activas conectadas.
- Verificado = última aprobada (no `no_esta`); vence a los 6 meses de revisada_en; «por vencer» 15 días antes.
- Inventario: columna y filtro Verificado / Por vencer / Vencido / Por aprobar / Sin verificar.

## Parte 4. Tandas y avance
- Pantalla de tandas en Equipos: todos los de gestión ven el avance de sus zonas; crean, mueven fechas y tiendas solo jefe y
  coordinador transversal. Estado a tiempo / por vencer (3 días o menos) / atrasada / terminada; tiendas sin tanda.
- Migración de datos idempotente con funciones congeladas; no hace nada si no hay tiendas o ya hay tandas. Imprime una línea
  con los códigos ISO que no encontró. Fechas y orden del diseño; desde la 7, inicio lunes cada 14 días desde 2027-04-12,
  técnicos +9 días, aprobación +11.

## Verificación final
Suite completa, `makemigrations --check`, consultas sin N+1 en listas, y recorrido a 360 y 1280 px como técnico y coordinador.
