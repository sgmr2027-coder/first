# Plan: correctivos, entrega 1

Qué se pide: `docs/prd-correctivos.md` (R1 a R7). Este plan dice cómo. Rama `correctivos`.

## 1. App `correctivos` (en INSTALLED_APPS y config/urls.py; app_name='correctivos', rutas bajo `correctivos/`)

### models.py
- `TipoServicio` (TextChoices): electrico Eléctrico, refrigeracion Refrigeración, proceso Proceso, mecanico Mecánico, metalmecanico Metalmecánico, hidrosanitario Hidrosanitario, especial Especial, infraestructura Infraestructura, gasodomesticos Gasodomésticos.
- `Estado`: borrador 'Borrador', en_revision 'En revisión', devuelto 'Devuelto', aprobado 'Aprobado'.
- `Carpeta`: use 'USE', sgen 'SGEn', general 'General'.
- Constantes: `LIMITES = {'descripcion': 220, 'diagnostico': 600, 'trabajo': 1500, 'conclusiones': 600}`, MAX_SALTOS=8, MAX_MATERIALES=8.
- `InformeCorrectivo`: ticket Char(8) unique; tienda FK PROTECT related_name='correctivos'; tecnico FK user PROTECT related_name='correctivos'; rack, planta, aire FK SET_NULL null (related_name='correctivos'); equipo Char(120) blank (texto que se imprime); fecha_inicio, fecha_fin Date null; tipo_servicio Char(20) choices blank; descripcion Char(220) blank; diagnostico, trabajo, conclusiones Text blank; uso_materiales Bool null; materiales JSON list default list (`[{'descripcion','cantidad' (str decimal normalizado),'unidad'}]`); paro Bool null; paro_desde, paro_hasta DateTime null; producto_perdido Bool null; producto_detalle Char(150) blank; estado; motivo_devolucion Text blank; enviado_en DateTime null (último envío); aprobado_por FK user PROTECT null related_name='+'; aprobado_en null; es_use, afecta_sgen Bool null; creado, actualizado.
  Ordering ['-creado','-pk'], índices (estado, -enviado_en) y (tecnico, estado).
  CheckConstraints: es_use=True implica afecta_sgen=True; estado aprobado si y solo si es_use y afecta_sgen no nulos (en los demás estados, ambos nulos).
  Propiedades: `carpeta` (Carpeta o None), `cerrado` (estado no es borrador ni devuelto), `aprobado`, `hora_fin` = enviado_en, `horas_paro` (Decimal 1 decimal, o None si falta un extremo).
- `Evento`: informe FK CASCADE related_name='eventos', momento, tipo (enviado, reenviado, devuelto, aprobado), usuario FK SET_NULL, detalle Text blank. Ordering momento, pk.
- Admin: InformeCorrectivo solo lectura (como firmas/admin.py SoloLectura).

### Zona.digito_ticket (inventory)
CharField(max_length=1, blank=True, verbose_name='Primer número del ticket MC'), validador de dígito 1-9. Migración 0015 esquema + 0016 datos: por nombre normalizado (inventory.normalizacion.clave o similar, congelado en la migración): contiene NORTE→1, MAGDALENA→3, SUR→2; no pisar uno ya puesto. Página Zonas: se muestra en la tarjeta y lo edita quien edita el encargado (es_admin), acción nueva `digito_ticket`, mismo estilo; botón con text-nowrap.

### services.py (toda escritura en transaction.atomic, con select_for_update().filter(pk=).order_by('pk').first() sin select_related)
- `validar_ticket(ticket, tienda, informe=None)`: acepta «123456», «mc 123456», «MC123456»; devuelve 'MC123456'. Errores claros: formato («El ticket son 6 números después de MC.»), tienda sin zona, zona sin número, primer número que no es el de la zona («MC123456 no corresponde a Magdalena: en esa zona el número empieza por 3.»), repetido («Ya existe un informe con el ticket MC… (nombre del técnico).»).
- `equipos_de(tienda)`: lista de (valor, texto) de racks, plantas y aires activos: 'rack:ID','planta:ID','aire:ID'.
- `crear(tecnico, tienda, ticket)` → borrador. Capturar IntegrityError del unique.
- `guardar(informe, campos)`; `enviar(informe, usuario)`: solo el dueño, desde borrador o devuelto; revalida TODO en el servidor incluidos ticket/zona y fotos (operations.fotos.faltantes); pone enviado_en, limpia motivo_devolucion, evento enviado/reenviado, y llama firmas.services.firmar_cierre.
- `aprobar(informe, usuario, es_use, afecta_sgen, metodo)`: estado en_revision; papel_de == COORDINADOR; exige la firma EJECUTA («Falta la firma del técnico.»); es_use fuerza afecta_sgen=True; es_use None o (no USE y afecta_sgen None) = error; estado aprobado, aprobado_por/en, evento con detalle de la carpeta, y firmas.services.firmar(..., Metodo.CONTRASENA) en la MISMA transacción.
- `devolver(informe, usuario, motivo)`: mismo permiso; motivo mínimo 10 caracteres; borra la FirmaInforme EJECUTA (la única firma posible en ese estado) y anota en el evento quién había firmado y su código (huella[:12]).
- `eliminar(informe, usuario)`: solo el dueño y solo en borrador.
Todos los errores son ValidationError con mensaje en español.

### permisos.py
`visibles(usuario)`: técnico → los suyos; gestión → limitar_a_zonas y excluye borradores; otros → none(). El borrador solo lo ve su dueño.

### Formulario
- `NuevoForm`: tienda (desplegable + buscador, mismo patrón de templates/transportes/registrar.html) y ticket (input-group con «MC» fijo, inputmode numeric, maxlength 6).
- `InformeForm`: todos los campos. Guardar borrador es tolerante (solo límites, saltos ≤8 y formato); finalizar exige todo según el PRD R2. Equipo: select con equipos_de(tienda) + «Otro» → texto obligatorio. Materiales: 8 filas máximo, agregar/quitar filas con JS; sin JS se ven 3. Fechas: no futuras, fin ≥ inicio; paro_hasta opcional («sigue fuera de servicio»), ≥ paro_desde, no futuras. Cantidad > 0, acepta coma decimal. Si uso_materiales es No se guardan [] ; si paro o producto es No se limpian sus campos.
- Contador «n / límite» en los textos, maxlength en el campo. OJO: el navegador envía \r\n; normaliza a \n antes de medir.
- Si al editar cambia la tienda se vuelve a validar el ticket y el equipo debe ser de la tienda nueva.

### Vistas (todas con login; 404 a lo ajeno)
lista `correctivos/`; nuevo `correctivos/nuevo/` (?rack=ID prellena tienda y luego equipo; pásalo como campo oculto validado contra la tienda); datos de tienda `correctivos/tienda/<id>/` JSON {codigo,nombre,direccion,zona,digito,coordinador,jefe} para llenar solo el recuadro del punto de venta (solo técnicos); editar `correctivos/<pk>/editar/` (dueño, borrador o devuelto; accion=guardar|finalizar; muestra arriba el motivo si fue devuelto); detalle `correctivos/<pk>/`; aprobar, devolver, eliminar (POST); pdf `correctivos/<pk>/pdf/` con firmas.pdf.disposicion como los demás PDF, usando `correctivos.pdf.generar(informe, url)` → bytes. **correctivos/pdf.py lo escribe otra persona: no lo toques ni lo crees**; en tus pruebas haz mock si aún no existe.
- Tras finalizar: `return pedir_firma(request, informe, destino=url del detalle) or redirect(detalle)`.
- Aprobar pide contraseña con el mismo límite de intentos que firmas.views.firmar: extrae de ahí un ayudante común en firmas/clave.py y úsalo en los dos lados, sin cambiar el comportamiento actual.

### Lista
Pestañas con conteo (?vista=): técnico: por_terminar (borrador y devuelto), revision, use, sgen, general. Gestión: revision (por defecto), devueltos, use, sgen, general. Vista inválida → la primera. Para el técnico la primera es por_terminar si tiene alguno, si no revision. Filtros: zona, tienda, técnico (solo gestión), desde, hasta, ticket. 25 por página; la selección es por página.
Reutiliza static/js/informes.js (vista previa, ZIP, firma en lote del jefe): mueve de dashboard.html a plantillas parciales la barra de selección, los dos modales y las marcas de firma, inclúyelas en ambas páginas y conserva los mismos ids; los estilos que haya en el <style> de dashboard.html y necesiten ambas páginas pásalos a static/css/sigma.css sin cambiar cómo se ve Reportes. En informes.js: si el enlace trae data-carpeta, el archivo va al ZIP dentro de esa carpeta; nombre único por carpeta. `next` de firma: ya usa location; debe volver a Correctivos.
Columnas: Ticket, Punto de venta/zona, Equipo, Técnico, Fecha, Estado o carpeta, Firmas, Informe (icono PDF) y enlace al detalle. En celular en tarjetas como tabla-informes. data-firmable=1 solo para el jefe en aprobados sin su firma, y para el técnico si le falta la suya; NUNCA para el coordinador (aprueba en el detalle).

### Detalle
Todos los datos, fotos, firmas, línea de tiempo, botón PDF. Al coordinador encargado, en revisión: botones «Devolver» (modal con motivo) y «Aprobar» (modal del PRD R3: ¿Seguro?, USE Sí/No, SGEn Sí/No, contraseña). JS: USE=Sí marca SGEn=Sí y lo deshabilita (el servidor lo impone igual); USE=No lo habilita y lo deja sin marcar. Si hay error, el modal se reabre con el mensaje y lo elegido, sin la contraseña. A otro usuario de gestión se le dice quién debe aprobar.

## 2. Cambios en apps existentes
- operations: FotoIntervencion.correctivo FK CASCADE null related_name='fotos'; check constraint de un solo registro con 5 (escríbelo con un ayudante como firmas.models._solo); `registro` lo contempla. MomentoFoto nuevos: diagnostico 'Diagnóstico inicial', trabajo 'Trabajo realizado', conclusion 'Conclusión' (máx 2 cada uno, obligatorios, solo en correctivos; los demás momentos no aplican a correctivos). Ajusta fotos.py (momentos_de, obligatorias por registro, _campo, faltantes, secciones; CAJAS_PDF no aplica) y SubirFotoView/FotoView/EliminarFotoView (tipo 'correctivo': solo el dueño, abierto; ver: correctivos.permisos.visibles).
- firmas: REGISTROS + 'correctivo' (FK PROTECT, constraints, migración); TIPOS['correctivo']; _CAMPOS['correctivo'] = todo lo que escribe el técnico + enviado_en, tecnico_id, tienda_id, ticket (NO es_use, afecta_sgen, estado ni aprobación, porque se ponen después de que firma el técnico); tienda_de; cerrado = informe.cerrado; en `firmar`: si es correctivo y el papel no es EJECUTA, exige estado aprobado («Primero lo aprueba el coordinador.»). marcar_firmas debe soportarlo y no dar puedo_firmar al coordinador, ni al jefe si no está aprobado. pendientes_de NO cambia (Reportes no lista correctivos); el jefe ve en Correctivos su propio «Pendientes de mi firma» como filtro (?firma=pendiente). `_pendientes` de Mi firma incluye los correctivos enviados del técnico sin su firma.
- users/navegacion.py: técnico y gestión tienen «Correctivos» (bi-wrench-adjustable), técnico en «Mi trabajo», gestión en «Seguimiento».
- Ficha de rack/unidad: en vez del botón Correctivo (POST a iniciar), un enlace del mismo aspecto a correctivos:nuevo?rack=ID, y la nota del cronómetro queda clara para los otros dos. El servidor sigue aceptando el POST viejo.
- README: una sección breve.

## 3. Reglas
- Código, comentarios y textos en español, simples, como el resto del proyecto. Sin dependencias nuevas.
- db.sqlite3 no se toca. makemigrations con `DEBUG=True DATABASE_URL=sqlite:///./db.sqlite3` (solo genera archivos; jamás `migrate`).
- PostgreSQL en producción: nada específico de SQLite.
- Escapa siempre; nada de |safe con datos de usuario; JSON a JS con json_script.
- Pruebas en correctivos/tests.py: ticket por zona, unicidad, permisos por rol y zona, 404 ajeno, borrador/finalizar, fotos obligatorias, aprobar (USE fuerza SGEn, sin responder no deja, contraseña mala, coordinador de otra zona, sin firma del técnico), devolver (anula firma y se puede reenviar), jefe solo aprobados, firmas:firmar no deja al coordinador saltarse la clasificación, carpetas exclusivas, migración de dígitos.
- Tests: `DATABASE_URL=sqlite:///./db.sqlite3 timeout 110 .venv/bin/python manage.py test --parallel 4 --settings=config.test_settings </dev/null 2>&1 | grep -E "^(Ran|OK|FAILED|FAIL|ERROR)"`. "cannot pickle 'traceback' object" = fallo oculto: corre esa app sin --parallel.
- No hagas commit ni push.
