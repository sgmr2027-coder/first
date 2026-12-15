/* Ingreso a SIGMA: al validar usuario y clave, un manómetro arranca (la aguja
   sube, pasa un poco y se asienta en la franja verde) con sonido de arranque
   de compresor y un clic de confirmación. El sonido se puede silenciar y el
   navegador lo recuerda. Sin JavaScript el formulario funciona igual. */
(function () {
  'use strict';
  var form = document.getElementById('form-ingreso');
  if (!form || !window.fetch) return;
  var CLAVE = 'sigma-sonido';
  var boton = document.getElementById('sonido-ingreso');
  var reducido = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function sonidoActivo() { try { return localStorage.getItem(CLAVE) !== '0'; } catch (e) { return true; } }
  function pintarBoton() {
    if (!boton) return;
    var on = sonidoActivo();
    boton.setAttribute('aria-pressed', on ? 'false' : 'true');
    boton.setAttribute('aria-label', on ? 'Silenciar sonido de ingreso' : 'Activar sonido de ingreso');
    boton.title = on ? 'Sonido de ingreso activado' : 'Sonido de ingreso silenciado';
    boton.querySelector('i').className = 'bi ' + (on ? 'bi-volume-up' : 'bi-volume-mute');
  }
  if (boton) {
    pintarBoton();
    boton.addEventListener('click', function () {
      try { localStorage.setItem(CLAVE, sonidoActivo() ? '0' : '1'); } catch (e) {}
      pintarBoton();
    });
  }

  /* ── Sonido (sintetizado, sin archivos) ─────────────────────────────── */
  function sonar(ctx) {
    var t = ctx.currentTime + 0.02;
    var salida = ctx.createGain();
    salida.gain.value = 0.9;
    salida.connect(ctx.destination);

    // Arranque de compresor: zumbido grave que sube de vueltas.
    var filtro = ctx.createBiquadFilter();
    filtro.type = 'lowpass';
    filtro.frequency.setValueAtTime(260, t);
    filtro.frequency.exponentialRampToValueAtTime(1500, t + 0.95);
    var motor = ctx.createGain();
    motor.gain.setValueAtTime(0.0001, t);
    motor.gain.exponentialRampToValueAtTime(0.09, t + 0.25);
    motor.gain.setValueAtTime(0.09, t + 0.8);
    motor.gain.exponentialRampToValueAtTime(0.0001, t + 1.15);
    filtro.connect(motor).connect(salida);
    [0, 7].forEach(function (desafino) {
      var o = ctx.createOscillator();
      o.type = 'sawtooth';
      o.detune.value = desafino;
      o.frequency.setValueAtTime(38, t);
      o.frequency.exponentialRampToValueAtTime(118, t + 0.95);
      o.connect(filtro);
      o.start(t); o.stop(t + 1.2);
    });

    // Clic mecánico cuando la aguja se asienta.
    var n = Math.floor(ctx.sampleRate * 0.04);
    var buffer = ctx.createBuffer(1, n, ctx.sampleRate);
    var datos = buffer.getChannelData(0);
    for (var i = 0; i < n; i++) datos[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / n, 4);
    var ruido = ctx.createBufferSource();
    ruido.buffer = buffer;
    var banda = ctx.createBiquadFilter();
    banda.type = 'bandpass'; banda.frequency.value = 2600; banda.Q.value = 1.2;
    var clic = ctx.createGain(); clic.gain.value = 0.55;
    ruido.connect(banda).connect(clic).connect(salida);
    ruido.start(t + 1.02);

    // Confirmación: dos notas limpias, sistema en línea.
    [[880, 1.08, 0.12], [1318.5, 1.2, 0.32]].forEach(function (nota) {
      var o = ctx.createOscillator(), g = ctx.createGain();
      o.type = 'sine'; o.frequency.value = nota[0];
      g.gain.setValueAtTime(0.0001, t + nota[1]);
      g.gain.exponentialRampToValueAtTime(0.07, t + nota[1] + 0.015);
      g.gain.exponentialRampToValueAtTime(0.0001, t + nota[1] + nota[2]);
      o.connect(g).connect(salida);
      o.start(t + nota[1]); o.stop(t + nota[1] + nota[2] + 0.05);
    });
  }

  /* ── Manómetro ──────────────────────────────────────────────────────── */
  function punto(angulo, r) {
    var a = angulo * Math.PI / 180;
    return [100 + r * Math.sin(a), 100 - r * Math.cos(a)];
  }
  function arco(desde, hasta, r) {
    var p = punto(desde, r), q = punto(hasta, r);
    return 'M' + p[0].toFixed(2) + ' ' + p[1].toFixed(2) + ' A' + r + ' ' + r + ' 0 ' +
      (hasta - desde > 180 ? 1 : 0) + ' 1 ' + q[0].toFixed(2) + ' ' + q[1].toFixed(2);
  }
  function manometro() {
    var marcas = '';
    for (var k = 0; k <= 24; k++) {
      var ang = -120 + k * 10, larga = k % 4 === 0;
      var a = punto(ang, 78), b = punto(ang, larga ? 66 : 71);
      marcas += '<line x1="' + a[0].toFixed(2) + '" y1="' + a[1].toFixed(2) + '" x2="' + b[0].toFixed(2) +
        '" y2="' + b[1].toFixed(2) + '" class="' + (larga ? 'larga' : '') + '"/>';
    }
    return '<svg viewBox="0 0 200 170" class="arranque-manometro" aria-hidden="true">' +
      '<path d="' + arco(-120, 120, 86) + '" class="pista"/>' +
      '<path d="' + arco(-120, -60, 86) + '" class="zona-rojo"/>' +
      '<path d="' + arco(40, 110, 86) + '" class="zona-verde"/>' +
      '<g class="marcas">' + marcas + '</g>' +
      '<g class="aguja"><path d="M100 104 L97.6 100 L100 30 L102.4 100 Z"/></g>' +
      '<circle cx="100" cy="100" r="7" class="eje"/><circle cx="100" cy="100" r="2.4" class="eje-centro"/>' +
      '</svg>';
  }
  function mostrar() {
    var capa = document.createElement('div');
    capa.className = 'arranque' + (reducido ? ' sin-movimiento' : '');
    capa.setAttribute('role', 'status');
    capa.innerHTML = manometro() +
      '<p class="arranque-nombre">SIGMA</p><p class="arranque-estado">Sistema en línea</p>';
    document.body.appendChild(capa);
    requestAnimationFrame(function () { capa.classList.add('activo'); });
  }

  /* ── Envío ──────────────────────────────────────────────────────────── */
  var enviando = false;
  form.addEventListener('submit', function (ev) {
    if (enviando) { ev.preventDefault(); return; }
    ev.preventDefault();
    enviando = true;
    var ingresar = form.querySelector('[type=submit]');
    ingresar.disabled = true;
    // El audio se prepara dentro del clic: los navegadores lo exigen.
    var ctx = null;
    if (sonidoActivo()) {
      try { ctx = new (window.AudioContext || window.webkitAudioContext)(); ctx.resume(); } catch (e) { ctx = null; }
    }
    fetch(form.action, {
      method: 'POST', body: new FormData(form), credentials: 'same-origin',
      headers: { 'X-Sigma-Ingreso': '1' },
    }).then(function (r) {
      var tipo = r.headers.get('Content-Type') || '';
      if (r.ok && tipo.indexOf('application/json') === 0) {
        return r.json().then(function (d) {
          mostrar();
          if (ctx) sonar(ctx);
          setTimeout(function () { window.location.assign(d.url); }, reducido ? 700 : 1650);
        });
      }
      // Usuario o clave incorrectos (u otro error): se muestra la respuesta tal cual.
      return r.text().then(function (html) { document.open(); document.write(html); document.close(); });
    }).catch(function () {
      // Sin red o error inesperado: envío normal del formulario.
      HTMLFormElement.prototype.submit.call(form);
    });
  });
})();
