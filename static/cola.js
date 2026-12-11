// Reportes sin señal: se guardan en este teléfono y se envían cuando vuelve la conexión.
(() => {
  const usuario = document.body.dataset.usuario;      // solo hay con sesión abierta
  const csrf = document.body.dataset.csrf;
  const DIA = 24 * 3600e3, VIEJO = 2 * 3600e3, REINTENTO = 20000;
  const recordado = () => { try { return localStorage.getItem('usuario'); } catch { return null; } };
  if (usuario) try { localStorage.setItem('usuario', usuario); } catch { /* sin memoria: solo no habrá reporte sin señal */ }
  addEventListener('submit', e => {
    if (e.target.action && e.target.action.endsWith('/salir')) try { localStorage.removeItem('usuario'); } catch { /* nada */ }
  });

  // ------------------------------------------------------------ almacén del teléfono
  const abrir = () => new Promise((bien, mal) => {
    const p = indexedDB.open('zonacero', 1);
    p.onupgradeneeded = () => p.result.createObjectStore('reportes', { keyPath: 'clave' });
    p.onsuccess = () => bien(p.result);
    p.onerror = () => mal(p.error);
  });
  async function almacen(modo, hacer) {
    const db = await abrir();
    try {
      return await new Promise((bien, mal) => {
        const t = db.transaction('reportes', modo);
        const r = hacer(t.objectStore('reportes'));
        t.oncomplete = () => bien(r.result);
        t.onerror = t.onabort = () => mal(t.error);
      });
    } finally { db.close(); }
  }
  const guardar = r => almacen('readwrite', a => a.put(r));
  const borrar = clave => almacen('readwrite', a => a.delete(clave));
  async function mios() {
    const todos = await almacen('readonly', a => a.getAll());
    for (const r of todos) if (Date.now() - r.creado > DIA) await borrar(r.clave);  // nada personal queda guardado más de un día
    return todos.filter(r => Date.now() - r.creado <= DIA && r.usuario === (usuario || recordado()));
  }

  async function encolar(formulario) {
    const de = usuario || recordado();
    if (!de) throw new Error('Para guardar reportes sin señal, primero inicia sesión con conexión.');
    const campos = [...new FormData(formulario)].filter(([k, v]) => k !== 'csrf_token' && !(v instanceof File && !v.size));
    await guardar({ clave: crypto.randomUUID(), usuario: de, creado: Date.now(), campos });
  }

  // ------------------------------------------------------------ mensaje arriba de la página
  let caja = null;
  function mensaje(texto, clase, ...acciones) {
    if (!caja) {
      caja = document.createElement('div');
      caja.id = 'cola';
      caja.setAttribute('role', 'status');
      document.querySelector('main').prepend(caja);
    }
    caja.className = 'msg ' + clase;
    caja.replaceChildren(Object.assign(document.createElement('p'), { textContent: texto }));
    const fila = document.createElement('div');
    fila.className = 'actions';
    acciones.forEach(a => fila.append(a));
    if (acciones.length) caja.append(fila);
  }
  const boton = (texto, hacer) => Object.assign(document.createElement('button'), { type: 'button', className: 'ghost', textContent: texto, onclick: hacer });
  const enlace = (texto, href) => Object.assign(document.createElement('a'), { className: 'btn ghost', textContent: texto, href });
  const botonBorrar = r => boton('Borrar', async () => { if (confirm('¿Borrar este reporte sin enviarlo?')) { await borrar(r.clave); caja.remove(); caja = null; enviarTodos(); } });
  const enEspera = () => mensaje('Tu reporte está guardado en este teléfono, pero TODAVÍA NO se ha enviado. Se enviará cuando haya señal y tengas la app abierta. Si hay vidas en peligro, llama al 123.', 'warn', enlace('Llamar al 123', 'tel:123'));

  // ------------------------------------------------------------ enviar
  const hayServidor = async () => {
    try { return (await fetch('/healthz', { cache: 'no-store', signal: AbortSignal.timeout(6000) })).ok; } catch { return false; }
  };
  let ocupado = false, espera = null;
  async function enviarTodos() {
    if (ocupado) return;
    ocupado = true;
    clearTimeout(espera);
    try {
      for (const r of await mios()) if (!await enviar(r)) break;
    } catch { /* sin almacén (modo privado) no hay nada que enviar */ }
    ocupado = false;
  }
  async function enviar(r, seguro) {
    if (!usuario) {
      mensaje('Tienes un reporte sin enviar. Inicia sesión para enviarlo.', 'warn');
      return false;
    }
    if (!seguro && Date.now() - r.creado > VIEJO) {
      mensaje(`Tienes un reporte sin enviar, escrito a las ${new Date(r.creado).toLocaleTimeString('es-CO', { hour: '2-digit', minute: '2-digit' })}. ¿La emergencia sigue?`, 'warn',
        boton('Sí, enviarlo', () => enviar(r, true)), botonBorrar(r));
      return false;
    }
    const cuerpo = new FormData();
    r.campos.forEach(([k, v]) => cuerpo.append(k, v));
    cuerpo.append('clave', r.clave);
    cuerpo.append('escrito', r.creado);
    let resp;
    try {
      resp = await fetch('/emergencias/sin-senal', { method: 'POST', body: cuerpo, headers: { 'X-CSRFToken': csrf }, signal: AbortSignal.timeout(60000) });
    } catch {
      enEspera();
      espera = setTimeout(enviarTodos, REINTENTO);
      return false;
    }
    if (resp.redirected) {
      mensaje('Tienes un reporte sin enviar. Inicia sesión para enviarlo.', 'warn', enlace('Entrar', '/entrar'));
      return false;
    }
    const datos = await resp.json().catch(() => ({}));
    if (resp.ok) {
      await borrar(r.clave);
      mensaje('Tu reporte ya se envió. Un coordinador lo verificará.', 'ok', enlace('Ver reporte', datos.url));
      return true;
    }
    if (datos.cerca) {
      mensaje('Tu reporte no se ha enviado: ya hay otro cerca de ese punto. Míralo en el mapa antes de enviarlo.', 'warn', enlace('Ver el mapa', '/emergencias'),
        boton('Es otra emergencia, enviarlo', () => { r.campos.push(['confirmo', '1']); enviar(r, true); }), botonBorrar(r));
    } else {
      mensaje('Tu reporte no se ha enviado: ' + (datos.error || 'el servidor tuvo un problema.'), 'bad', boton('Reintentar', () => enviar(r, true)), botonBorrar(r));
    }
    return false;
  }

  // ------------------------------------------------------------ formulario normal, si justo se va la señal
  const form = document.getElementById('reportar');
  if (form) addEventListener('submit', async e => {
    if (e.target !== form || e.defaultPrevented) return;
    e.preventDefault();
    if (await hayServidor()) return form.submit();
    try {
      await encolar(form);
      form.hidden = true;
      enEspera();
      espera = setTimeout(enviarTodos, REINTENTO);
    } catch (error) {
      mensaje(error.message || 'No se pudo guardar el reporte.', 'bad');
      form.querySelectorAll('button').forEach(b => { b.disabled = false; });
    }
    scrollTo({ top: 0, behavior: 'smooth' });
  });

  // ------------------------------------------------------------ página «Sin conexión»
  const rapido = document.getElementById('reporte-rapido');
  if (rapido) {
    const estado = document.getElementById('gps-rapido');
    const ubicar = () => {
      estado.textContent = 'Buscando tu ubicación…';
      if (!navigator.geolocation) { estado.textContent = 'Este teléfono no tiene GPS.'; return; }
      navigator.geolocation.getCurrentPosition(p => {
        rapido.lat.value = p.coords.latitude.toFixed(6);
        rapido.lng.value = p.coords.longitude.toFixed(6);
        rapido.precision.value = Math.round(p.coords.accuracy);
        estado.textContent = `Ubicación lista (±${Math.round(p.coords.accuracy)} m).`;
      }, () => { estado.textContent = 'No pudimos obtener tu ubicación. Activa el GPS y toca «Usar mi ubicación».'; },
      { enableHighAccuracy: true, timeout: 30000, maximumAge: 60000 });
    };
    document.getElementById('ubicar-rapido').onclick = ubicar;
    if (recordado()) {
      rapido.hidden = false;
      ubicar();
    }
    rapido.addEventListener('submit', async e => {
      e.preventDefault();
      if (!rapido.lat.value) { estado.textContent = 'Falta la ubicación: activa el GPS y toca «Usar mi ubicación».'; return; }
      try {
        await encolar(rapido);
        rapido.hidden = true;
        enEspera();
      } catch (error) { mensaje(error.message || 'No se pudo guardar.', 'bad'); }
      scrollTo({ top: 0 });
    });
    mios().then(l => { if (l.length) enEspera(); }).catch(() => {});
    // Al volver la señal se abre la app de verdad, que es la que puede enviar. No interrumpe si está escribiendo.
    const volver = async () => {
      if (!rapido.hidden && rapido.referencia.value) return;
      if (navigator.onLine && await hayServidor()) location.replace('/');
    };
    addEventListener('online', volver);
    setInterval(volver, REINTENTO);
    return;
  }

  addEventListener('online', enviarTodos);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) enviarTodos(); });
  enviarTodos();
})();
