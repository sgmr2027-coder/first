// Informe de correctivo: datos del punto de venta, contadores, materiales, preguntas Sí/No
// y los cuadros de aprobar o devolver.
(function () {
  'use strict';

  const porId = (id) => document.getElementById(id);

  // ── Punto de venta: buscador y recuadro que se llena solo ────────────────

  const tienda = porId('id_tienda');
  const caja = porId('datos-tienda');
  if (tienda && caja) {
    const buscar = porId('buscar-tienda');
    const opciones = Array.from(tienda.options);
    buscar.hidden = false;
    buscar.addEventListener('input', () => {
      const q = buscar.value.trim().toLowerCase();
      let primera = null;
      opciones.forEach((o) => {
        const ok = !o.value || !q || o.text.toLowerCase().includes(q);
        o.hidden = !ok;
        if (ok && o.value && !primera) primera = o;
      });
      if (q && primera && (tienda.selectedIndex <= 0 || tienda.options[tienda.selectedIndex].hidden)) {
        tienda.value = primera.value;
        tienda.dispatchEvent(new Event('change', { bubbles: true }));
      }
    });

    const equipo = porId('id_equipo');
    let pedido = null;
    tienda.addEventListener('change', async () => {
      if (pedido) pedido.abort();
      if (!tienda.value) { caja.hidden = true; return; }
      pedido = new AbortController();
      try {
        const r = await fetch(caja.dataset.url.replace('/0/', '/' + tienda.value + '/'),
          { signal: pedido.signal, headers: { Accept: 'application/json' } });
        if (!r.ok || r.redirected) throw new Error('sin datos');
        const datos = await r.json();
        caja.querySelectorAll('[data-dato]').forEach((el) => { el.textContent = datos[el.dataset.dato] || '—'; });
        const digito = porId('ayuda-digito');
        if (digito) {
          digito.textContent = datos.digito ? 'En esta zona el número empieza por ' + datos.digito + '.'
            : 'Esta zona no tiene número de ticket: pide que lo pongan en Zonas.';
        }
        caja.hidden = false;
        if (equipo) {
          const actual = equipo.value;
          const nuevas = [['', 'Elige el equipo'], ...datos.equipos, ['otro', 'Otro']];
          equipo.replaceChildren(...nuevas.map(([valor, texto]) => new Option(texto, valor)));
          equipo.value = actual;
          if (equipo.selectedIndex < 0) equipo.value = '';
          equipo.dispatchEvent(new Event('change', { bubbles: true }));
        }
      } catch (e) {
        if (e.name !== 'AbortError') caja.hidden = true;
      }
    });
  }

  // ── Contadores de caracteres ──────────────────────────────────────────────

  document.querySelectorAll('textarea.con-contador').forEach((campo) => {
    const contador = document.createElement('div');
    contador.className = 'form-text text-end';
    campo.after(contador);
    const contar = () => { contador.textContent = campo.value.length + ' / ' + campo.maxLength; };
    campo.addEventListener('input', contar);
    contar();
  });

  // ── Lo que solo se ve según la respuesta ──────────────────────────────────

  function mostrarSegun() {
    document.querySelectorAll('[data-si]').forEach((bloque) => {
      const [nombre, valor] = bloque.dataset.si.split(':');
      const campo = document.querySelector('select[name="' + nombre + '"]')
        || document.querySelector('input[name="' + nombre + '"]:checked');
      bloque.hidden = !campo || campo.value !== valor;
    });
  }
  document.addEventListener('change', mostrarSegun);
  mostrarSegun();

  // ── Materiales ────────────────────────────────────────────────────────────

  const filas = porId('materiales');
  if (filas) {
    const MAXIMO = Number(filas.dataset.maximo);
    const agregar = porId('agregar-material');
    const actualizar = () => {
      const n = filas.children.length;
      agregar.hidden = n >= MAXIMO;
      filas.querySelectorAll('.quitar-material').forEach((b) => { b.hidden = false; });
    };
    agregar.addEventListener('click', () => {
      const nueva = filas.firstElementChild.cloneNode(true);
      nueva.querySelectorAll('input').forEach((c) => { c.value = ''; });
      filas.append(nueva);
      actualizar();
      nueva.querySelector('input').focus();
    });
    filas.addEventListener('click', (evento) => {
      const boton = evento.target.closest('.quitar-material');
      if (!boton) return;
      const fila = boton.closest('.fila-material');
      if (filas.children.length > 1) fila.remove();
      else fila.querySelectorAll('input').forEach((c) => { c.value = ''; });
      actualizar();
    });
    actualizar();
  }

  // ── Aprobar: un equipo USE siempre afecta el SGEn ─────────────────────────

  const aprobar = porId('form-aprobar');
  if (aprobar) {
    const sgenSi = aprobar.querySelector('[name=afecta_sgen][value=si]');
    const sgen = Array.from(aprobar.querySelectorAll('[name=afecta_sgen]'));
    let forzado = false;
    const ajustar = () => {
      const use = aprobar.querySelector('[name=es_use]:checked');
      const esUse = !!use && use.value === 'si';
      if (esUse) sgenSi.checked = true;
      else if (forzado) sgen.forEach((c) => { c.checked = false; });
      sgen.forEach((c) => { c.disabled = esUse; });
      forzado = esUse;
    };
    aprobar.querySelectorAll('[name=es_use]').forEach((c) => c.addEventListener('change', ajustar));
    ajustar();
  }

  // Si el servidor no aceptó, el cuadro se vuelve a abrir con el mensaje.
  const abierto = document.querySelector('.modal[data-abrir]');
  if (abierto && window.bootstrap) bootstrap.Modal.getOrCreateInstance(abierto).show();
})();
