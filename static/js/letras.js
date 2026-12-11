/* Valor en letras mientras se digita (vista previa). Misma lógica que
   transportes/letras.py; el valor guardado lo calcula el servidor. */
(function () {
  var U = ['', 'uno', 'dos', 'tres', 'cuatro', 'cinco', 'seis', 'siete', 'ocho', 'nueve',
    'diez', 'once', 'doce', 'trece', 'catorce', 'quince', 'dieciséis', 'diecisiete',
    'dieciocho', 'diecinueve', 'veinte', 'veintiuno', 'veintidós', 'veintitrés',
    'veinticuatro', 'veinticinco', 'veintiséis', 'veintisiete', 'veintiocho', 'veintinueve'];
  var D = ['', '', '', 'treinta', 'cuarenta', 'cincuenta', 'sesenta', 'setenta', 'ochenta', 'noventa'];
  var C = ['', 'ciento', 'doscientos', 'trescientos', 'cuatrocientos', 'quinientos',
    'seiscientos', 'setecientos', 'ochocientos', 'novecientos'];

  function h999(n) {
    if (n === 100) return 'cien';
    var c = Math.floor(n / 100), r = n % 100, p = [];
    if (c) p.push(C[c]);
    if (r < 30) { if (r) p.push(U[r]); }
    else { var d = Math.floor(r / 10), u = r % 10; p.push(D[d] + (u ? ' y ' + U[u] : '')); }
    return p.join(' ');
  }
  function apocopar(t) {
    if (/veintiuno$/.test(t)) return t.replace(/veintiuno$/, 'veintiún');
    if (/uno$/.test(t)) return t.replace(/uno$/, 'un');
    return t;
  }
  function h999999(n) {
    var m = Math.floor(n / 1000), r = n % 1000, p = [];
    if (m === 1) p.push('mil'); else if (m) p.push(apocopar(h999(m)) + ' mil');
    if (r) p.push(h999(r));
    return p.join(' ');
  }
  function letras(n) {
    if (n === 0) return 'cero';
    var mi = Math.floor(n / 1000000), r = n % 1000000, p = [];
    if (mi === 1) p.push('un millón'); else if (mi) p.push(apocopar(h999999(mi)) + ' millones');
    if (r) p.push(h999999(r));
    return apocopar(p.join(' '));
  }
  window.pesosEnLetras = function (valor) {
    var v = parseInt(valor, 10) || 0;
    var t = letras(v);
    if (v && v % 1000000 === 0) t += ' de';
    t += (v === 1 ? ' peso' : ' pesos') + ' COP (moneda legal colombiana)';
    return t.charAt(0).toUpperCase() + t.slice(1);
  };
  window.formatoPesos = function (valor) {
    return '$ ' + (parseInt(valor, 10) || 0).toLocaleString('es-CO');
  };
})();
