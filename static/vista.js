// Letra grande y alto contraste. Va en el <head> para que la página no parpadee al abrir.
(() => {
  const leer = k => { try { return localStorage.getItem('vista-' + k) === '1'; } catch { return false; } };
  const modos = ['grande', 'contraste'];
  modos.forEach(k => document.documentElement.classList.toggle(k, leer(k)));
  addEventListener('DOMContentLoaded', () => modos.forEach(k => {
    const caja = document.getElementById('vista-' + k);
    if (!caja) return;
    caja.checked = leer(k);
    caja.onchange = () => {
      try { localStorage.setItem('vista-' + k, caja.checked ? '1' : '0'); } catch { /* sin memoria: dura hasta salir */ }
      document.documentElement.classList.toggle(k, caja.checked);
    };
  }));
})();
