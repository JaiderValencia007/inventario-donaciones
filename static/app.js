// En todas las páginas: doble clic, app instalable y avisos en el celular.
(() => {
  const $ = id => document.getElementById(id);

  // ------------------------------------------------------------ evita registrar dos veces por doble clic
  addEventListener('submit', e => {
    if (!e.defaultPrevented) setTimeout(() => e.target.querySelectorAll('button').forEach(b => { b.disabled = true; }));
  });
  addEventListener('pageshow', () => document.querySelectorAll('button:disabled').forEach(b => { b.disabled = false; }));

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
      estado.textContent = 'Entérate al instante de las emergencias, aunque la app esté cerrada.';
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
