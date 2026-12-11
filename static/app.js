// En todas las páginas: doble clic, app instalable y avisos en el celular.
(() => {
  const $ = id => document.getElementById(id);

  // ------------------------------------------------------------ evita registrar dos veces por doble clic
  addEventListener('submit', e => {
    if (e.defaultPrevented) return;
    const vacia = [...e.target.querySelectorAll('.foto[data-obligatoria]')].find(f => ![...f.querySelectorAll('input')].some(i => i.files.length));
    if (vacia) {
      e.preventDefault();
      vacia.classList.add('falta');
      vacia.querySelector('.foto-estado').textContent = 'Falta esta foto.';
      vacia.scrollIntoView({ behavior: 'smooth', block: 'center' });
      return;
    }
    if (e.target.dataset.confirmar && !confirm(e.target.dataset.confirmar)) return e.preventDefault();
    setTimeout(() => e.target.querySelectorAll('button').forEach(b => { b.disabled = true; }));
  });
  addEventListener('pageshow', () => document.querySelectorAll('button:disabled').forEach(b => { b.disabled = false; }));

  // ------------------------------------------------------------ fotos: tomar o elegir, con vista previa
  document.querySelectorAll('.foto').forEach(f => {
    const entradas = [...f.querySelectorAll('input')], img = f.querySelector('img');
    entradas.forEach(i => i.addEventListener('change', () => {
      if (!i.files.length) return;
      entradas.forEach(o => { if (o !== i) o.value = ''; });
      if (img.src) URL.revokeObjectURL(img.src);
      img.src = URL.createObjectURL(i.files[0]);
      img.hidden = false;
      f.classList.remove('falta');
      f.querySelector('.foto-estado').textContent = 'Lista. Revisa que se vea bien.';
    }));
  });

  // ------------------------------------------------------------ ver la contraseña que se escribe
  document.querySelectorAll('input[type=password]').forEach(i => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'ver';
    b.textContent = 'Ver';
    const caja = document.createElement('span');
    caja.className = 'clave';
    i.replaceWith(caja);
    caja.append(i, b);
    b.onclick = () => {
      i.type = i.type === 'password' ? 'text' : 'password';
      b.textContent = i.type === 'password' ? 'Ver' : 'Ocultar';
    };
    i.form.addEventListener('submit', () => { i.type = 'password'; });
  });
  document.querySelectorAll('[data-seleccionar]').forEach(i => i.addEventListener('focus', () => i.select()));

  // ------------------------------------------------------------ app instalable
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
  const instalada = matchMedia('(display-mode: standalone)').matches || navigator.standalone;
  const iphone = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);

  let instalar = null;
  addEventListener('beforeinstallprompt', e => {
    e.preventDefault();
    instalar = e;
    if ($('instalar')) $('instalar').hidden = false;
  });
  if ($('instalar')) $('instalar').onclick = async () => {
    if (!instalar) return;
    instalar.prompt();
    await instalar.userChoice;
    instalar = null;
    $('instalar').hidden = true;
  };

  // ------------------------------------------------------------ avisos
  const datos = document.body.dataset;
  if (!datos.usuario) return;  // sin sesión
  const soporta = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;

  const enviar = (url, cuerpo) => fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': datos.csrf },
    body: cuerpo ? JSON.stringify(cuerpo) : '{}',
  }).then(r => { if (!r.ok || r.redirected) throw new Error('El servidor no respondió.'); });

  const bytes = b64 => Uint8Array.from(atob(b64.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
  const suscripcion = async () => (await navigator.serviceWorker.ready).pushManager.getSubscription();

  async function activar() {
    if (await Notification.requestPermission() !== 'granted') {
      throw new Error('No diste permiso. Actívalo en los ajustes de notificaciones del navegador.');
    }
    const registro = await navigator.serviceWorker.ready;
    const s = await registro.pushManager.getSubscription()
      || await registro.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(datos.llave) });
    await enviar('/avisos/suscripcion', s.toJSON());
  }

  async function desactivar() {
    const s = await suscripcion();
    await enviar('/avisos/suscripcion/quitar');
    if (s) await s.unsubscribe();
  }

  // Mantiene este dispositivo a nombre de quien tiene la sesión abierta.
  if (soporta && Notification.permission === 'granted' && sessionStorage.avisos !== datos.usuario) {
    suscripcion().then(s => s && enviar('/avisos/suscripcion', s.toJSON()))
      .then(() => { sessionStorage.avisos = datos.usuario; }).catch(() => {});
  }

  // ------------------------------------------------------------ invitación en otras páginas
  if ($('invitar-avisos') && soporta && Notification.permission === 'default') $('invitar-avisos').hidden = false;

  // ------------------------------------------------------------ página de avisos
  const estado = $('estado-avisos');
  if (!estado) return;
  async function mostrar() {
    $('activar').hidden = $('desactivar').hidden = $('probar').hidden = true;
    if (iphone && !instalada) {
      estado.textContent = 'En iPhone primero instala la app: abre esta página en Safari, toca Compartir y luego «Agregar a inicio». Después ábrela desde el ícono.';
    } else if (!soporta || !datos.llave) {
      estado.textContent = 'Este navegador no puede recibir avisos con la app cerrada. Prueba con Chrome.';
    } else if (Notification.permission === 'denied') {
      estado.textContent = 'Bloqueaste los avisos. Permítelos en los ajustes de notificaciones del navegador y vuelve a esta página.';
    } else if (Notification.permission === 'granted' && await suscripcion()) {
      estado.textContent = 'Este dispositivo recibe avisos, aunque la app esté cerrada.';
      $('desactivar').hidden = $('probar').hidden = false;
    } else {
      estado.textContent = estado.dataset.texto;
      $('activar').hidden = false;
    }
  }
  const accion = hacer => async e => {
    e.target.disabled = true;
    try { await hacer(); await mostrar(); } catch (error) { estado.textContent = error.message || 'No se pudo. Intenta de nuevo.'; }
    e.target.disabled = false;
  };
  $('activar').onclick = accion(activar);
  $('desactivar').onclick = accion(desactivar);
  mostrar();
})();
