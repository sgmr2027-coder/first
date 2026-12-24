// Lienzo para dibujar la firma: #lienzo, #borrar, #sin-trazo, #form-dibujo y el campo #dibujo.
(function () {
  const lienzo = document.getElementById('lienzo');
  if (!lienzo) return;
  const ctx = lienzo.getContext('2d');
  const aviso = document.getElementById('sin-trazo');
  let trazos = [], actual = null, ancho = 0, alto = 0;

  function medio(a, b) { return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]; }
  // Curvas por los puntos medios: el trazo queda suave.
  function dibujar() {
    ctx.clearRect(0, 0, ancho, alto);
    ctx.lineWidth = 2.4; ctx.lineCap = ctx.lineJoin = 'round';
    ctx.strokeStyle = ctx.fillStyle = '#18202c';
    for (const t of trazos) {
      ctx.beginPath();
      if (t.length === 1) { ctx.arc(t[0][0], t[0][1], 1.2, 0, 2 * Math.PI); ctx.fill(); continue; }
      ctx.moveTo(t[0][0], t[0][1]);
      for (let i = 1; i < t.length - 1; i++) {
        const m = medio(t[i], t[i + 1]);
        ctx.quadraticCurveTo(t[i][0], t[i][1], m[0], m[1]);
      }
      ctx.lineTo(t[t.length - 1][0], t[t.length - 1][1]);
      ctx.stroke();
    }
  }
  function ajustar() {
    const nuevoAncho = lienzo.clientWidth, nuevoAlto = lienzo.clientHeight;
    if (!nuevoAncho || (nuevoAncho === ancho && nuevoAlto === alto)) return;
    ancho = nuevoAncho; alto = nuevoAlto;
    // El servidor admite hasta 2000 x 1200 px.
    const escala = Math.min(window.devicePixelRatio || 1, 2000 / ancho, 1200 / alto);
    lienzo.width = Math.floor(ancho * escala); lienzo.height = Math.floor(alto * escala);
    ctx.setTransform(escala, 0, 0, escala, 0, 0);
    dibujar();
  }
  function punto(e) {
    const r = lienzo.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  }
  lienzo.addEventListener('pointerdown', function (e) {
    if (e.button) return;
    e.preventDefault();
    lienzo.setPointerCapture(e.pointerId);
    actual = [punto(e)]; trazos.push(actual); aviso.hidden = true; dibujar();
  });
  lienzo.addEventListener('pointermove', function (e) {
    if (!actual) return;
    actual.push(punto(e)); dibujar();
  });
  ['pointerup', 'pointercancel', 'lostpointercapture'].forEach(function (n) {
    lienzo.addEventListener(n, function () { actual = null; });
  });
  document.getElementById('borrar').addEventListener('click', function () { trazos = []; actual = null; dibujar(); });
  document.getElementById('form-dibujo').addEventListener('submit', function (e) {
    if (!trazos.length) { e.preventDefault(); aviso.hidden = false; return; }
    document.getElementById('dibujo').value = lienzo.toDataURL('image/png');
  });
  window.addEventListener('resize', ajustar);
  ajustar();
})();
