// Informe de correctivo: datos del punto de venta, contadores, materiales, preguntas Sí/No
// y los cuadros de aprobar o devolver.
(function () {
  'use strict';

  const porId = (id) => document.getElementById(id);

  // ── Punto de venta: buscador y recuadro que se llena solo ────────────────

  const tienda = porId('id_tienda');
  const caja = porId('datos-tienda');

  // El primer número del ticket es el de la zona: si no coincide, se marca en rojo al escribir.
  const ticket = porId('id_ticket');
  const errorTicket = porId('error-ticket');
  const ayudaDigito = porId('ayuda-digito');

  function marcarTicket(mensaje) {
    errorTicket.textContent = mensaje;
    ticket.classList.toggle('is-invalid', !!mensaje);
    ayudaDigito.hidden = !!mensaje;  // el aviso ya lo dice
    ticket.setAttribute('aria-invalid', mensaje ? 'true' : 'false');
  }

  function revisarTicket() {
    const digito = ayudaDigito.dataset.digito;
    const numero = ticket.value.replace(/\s+/g, '').replace(/^MC/i, '');
    const mal = !!digito && !!numero && numero[0] !== digito;
    const zona = caja.querySelector('[data-dato="zona"]').textContent;
    marcarTicket(mal ? 'Error: este código no es de esta zona. Los tickets de ' + zona
      + ' inician con el número ' + digito + '.' : '');
  }

  if (ticket && errorTicket) {
    ticket.setAttribute('aria-describedby', 'error-ticket ayuda-digito');
    ticket.addEventListener('input', revisarTicket);
    if (errorTicket.textContent.trim()) marcarTicket(errorTicket.textContent.trim());  // lo que dijo el servidor
    else revisarTicket();
  }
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
      ayudaDigito.dataset.digito = '';  // hasta saber la zona de la nueva tienda
      ayudaDigito.textContent = '';
      revisarTicket();
      if (!tienda.value) { caja.hidden = true; return; }
      pedido = new AbortController();
      try {
        const r = await fetch(caja.dataset.url.replace('/0/', '/' + tienda.value + '/'),
          { signal: pedido.signal, headers: { Accept: 'application/json' } });
        if (!r.ok || r.redirected) throw new Error('sin datos');
        const datos = await r.json();
        caja.querySelectorAll('[data-dato]').forEach((el) => { el.textContent = datos[el.dataset.dato] || '—'; });
        ayudaDigito.dataset.digito = datos.digito;
        ayudaDigito.textContent = datos.digito ? 'En esta zona el número empieza por ' + datos.digito + '.'
          : 'Esta zona no tiene número de ticket: pide que lo pongan en Zonas.';
        revisarTicket();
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
