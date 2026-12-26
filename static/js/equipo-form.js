/* Campos de equipos: registro (inventory) y verificación del inventario. Necesita los datos
   «filas-previas» (neveras y cámaras) y «compresores-previos» (racks) como json_script. */
(function () {
  var $ = function (id) { return document.getElementById(id); };
  if (!$('id_conexion')) return;  // solo neveras y cámaras
  function mostrar(nombre, si) {
    var caja = document.querySelector('[data-campo="' + nombre + '"]');
    if (caja) caja.hidden = !si;
  }

  // La lista de racks muestra solo los de la tienda y la clase elegidas.
  var tienda = $('id_tienda'), conexion = $('id_conexion'), rack = $('id_rack'), forma = $('id_forma');
  var opciones = Array.prototype.slice.call(rack.options);
  function ajustar() {
    var clase = conexion.value, elegido = rack.value, deTienda = tienda ? tienda.value : '';
    rack.innerHTML = '';
    opciones.forEach(function (o) {
      if (!o.value || (o.dataset.clase === clase && (!deTienda || o.dataset.tienda === deTienda))) rack.appendChild(o);
    });
    rack.value = elegido;
    if (rack.selectedIndex < 0) rack.selectedIndex = 0;
    mostrar('rack', clase === 'rack' || clase === 'unidad');
    if (forma) mostrar('forma_otra', forma.value === 'otra');
    if ($('sec-compresor')) $('sec-compresor').hidden = clase !== 'autocontenida';
  }
  [tienda, conexion, forma].forEach(function (el) { if (el) el.addEventListener('change', ajustar); });
  ajustar();

  var rla = $('id_compresor_rla'), lra = $('id_compresor_lra');
  function avisar() {
    var a = parseFloat(rla.value), b = parseFloat(lra.value);
    $('aviso-lra').hidden = !(b <= a);
  }
  if (rla) { rla.addEventListener('input', avisar); lra.addEventListener('input', avisar); avisar(); }

  // Filas de módulos o evaporadores.
  var cont = $('filas'), cantidad = $('id_cantidad'), prefijo = cont.dataset.prefijo, nombre = cont.dataset.nombre;
  var campos = [['medida_m', 'Medida (m)', 'decimal'], ['motores', 'Motores', 'numeric'],
                ['vatiaje', 'Vatiaje (W)', 'decimal'], ['voltaje', 'Voltaje (V)', 'text']];
  var previos = {};
  JSON.parse($('filas-previas').textContent).forEach(function (f) { previos[f.numero] = f; });
  function recordar() {
    cont.querySelectorAll('input').forEach(function (i) {
      previos[i.dataset.n] = previos[i.dataset.n] || {};
      previos[i.dataset.n][i.dataset.campo] = i.value;
    });
  }
  function pintar() {
    recordar();  // conserva lo escrito al cambiar la cantidad
    var total = parseInt(cantidad.value, 10);
    total = isNaN(total) || total < 0 ? 0 : Math.min(total, 30);
    cont.innerHTML = '';
    for (var n = 1; n <= total; n++) {
      var caja = document.createElement('div');
      caja.className = 'border rounded p-2 mb-2';
      caja.innerHTML = '<div class="d-flex justify-content-between align-items-center mb-1">' +
        '<span class="small fw-semibold">' + nombre + ' ' + n + '</span>' +
        (n > 1 ? '<button type="button" class="btn btn-outline-secondary btn-sm" data-copiar="' + n + '">Copiar del 1</button>' : '') +
        '</div><div class="row g-2"></div>';
      campos.forEach(function (c) {
        var col = document.createElement('label'), entrada = document.createElement('input');
        col.className = 'col-6 col-md-3 small';
        col.textContent = c[1];
        entrada.className = 'form-control';
        entrada.name = prefijo + '-' + n + '-' + c[0];
        entrada.inputMode = c[2];
        entrada.autocomplete = 'off';
        entrada.dataset.n = n;
        entrada.dataset.campo = c[0];
        entrada.value = (previos[n] || {})[c[0]] || '';
        col.appendChild(entrada);
        caja.lastChild.appendChild(col);
      });
      cont.appendChild(caja);
    }
    if (!total) cont.innerHTML = '<div class="small text-muted">Indica la cantidad para llenar cada uno.</div>';
  }
  cont.addEventListener('click', function (ev) {
    var boton = ev.target.closest('[data-copiar]');
    if (!boton) return;
    campos.forEach(function (c) {
      cont.querySelector('[name="' + prefijo + '-' + boton.dataset.copiar + '-' + c[0] + '"]').value =
        cont.querySelector('[name="' + prefijo + '-1-' + c[0] + '"]').value;
    });
  });
  cantidad.addEventListener('input', pintar);
  pintar();
})();
(function () {
  // Mayúsculas mientras se escribe.
  document.querySelectorAll('#form-equipo .text-uppercase').forEach(function (el) {
    el.addEventListener('input', function () {
      var p = el.selectionStart; el.value = el.value.toUpperCase(); try { el.setSelectionRange(p, p); } catch (e) {}
    });
  });

  // Aviso inmediato si el código ya existe.
  var codigo = document.getElementById('id_id_qr'), estado = document.getElementById('estado-codigo'), t;
  if (codigo && estado) codigo.addEventListener('input', function () {
    clearTimeout(t);
    var v = codigo.value.trim();
    if (!v) { estado.textContent = ''; return; }
    t = setTimeout(function () {
      fetch(estado.dataset.url + '?id_qr=' + encodeURIComponent(v))
        .then(function (r) { return r.json(); })
        .then(function (d) {
          estado.className = 'form-text ' + (d.disponible ? 'text-success' : 'text-danger fw-semibold');
          estado.innerHTML = d.disponible ? '<i class="bi bi-check-circle"></i> Código disponible: ' + d.normalizado
                                          : '<i class="bi bi-x-circle"></i> ' + d.mensaje;
        });
    }, 350);
  });

  // Filas de compresores según las cantidades.
  var cont = document.getElementById('compresores');
  if (!cont) return;
  var previos = {};
  JSON.parse(document.getElementById('compresores-previos').textContent).forEach(function (c) { previos[c.numero] = c; });
  var media = document.getElementById('id_compresores_media'), baja = document.getElementById('id_compresores_baja');
  function valor(n) { var x = parseInt(n.value, 10); return isNaN(x) || x < 0 ? 0 : Math.min(x, 20); }
  function pintar() {
    // Conserva lo escrito al cambiar las cantidades.
    cont.querySelectorAll('input').forEach(function (i) {
      var m = i.name.match(/^comp-(\d+)-(modelo|serie)$/);
      if (m) { previos[m[1]] = previos[m[1]] || {}; previos[m[1]][m[2]] = i.value; }
    });
    var nm = valor(media), nb = valor(baja), html = '';
    for (var n = 1; n <= nm + nb; n++) {
      var p = previos[n] || {}, temp = n <= nm ? 'Media' : 'Baja';
      html += '<div class="row g-2 align-items-center mb-2">' +
        '<div class="col-3 col-md-2 small fw-semibold">C' + n + ' <span class="badge ' + (n <= nm ? 'bg-info-subtle text-info-emphasis' : 'bg-primary-subtle text-primary-emphasis') + '">' + temp + '</span></div>' +
        '<div class="col"><input class="form-control form-control-sm text-uppercase" name="comp-' + n + '-modelo" placeholder="Modelo" value="' + (p.modelo || '').replace(/"/g, '&quot;') + '"></div>' +
        '<div class="col"><input class="form-control form-control-sm text-uppercase" name="comp-' + n + '-serie" placeholder="Serial" value="' + (p.serie || '').replace(/"/g, '&quot;') + '"></div></div>';
    }
    cont.innerHTML = html || '<div class="small text-muted">Indica cuántos compresores tiene el rack.</div>';
    cont.querySelectorAll('input').forEach(function (el) {
      el.addEventListener('input', function () { el.value = el.value.toUpperCase(); });
    });
  }
  media.addEventListener('input', pintar); baja.addEventListener('input', pintar);
  pintar();
})();
