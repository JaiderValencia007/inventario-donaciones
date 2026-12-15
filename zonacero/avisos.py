"""Avisos: se guardan en la base (centro de avisos) y además se envían al celular de quien los activó."""
import json
from base64 import urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for
from flask_login import current_user
from py_vapid import Vapid02
from pywebpush import WebPushException, webpush

from . import limiter
from .db import get_db
from .permisos import requiere

bp = Blueprint("avisos", __name__, url_prefix="/avisos")

VIGENCIA = 3600  # segundos que el servicio de push intenta entregar un aviso
MAX_DISPOSITIVOS = 10
# Solo se envía a los servicios de push de los navegadores: el endpoint lo manda el usuario y podría apuntar a cualquier parte.
SERVICIOS = ("fcm.googleapis.com", "jmt17.google.com", ".push.services.mozilla.com", ".push.apple.com", ".notify.windows.com")


def init_app(app):
    app.extensions["push"] = ThreadPoolExecutor(8, thread_name_prefix="push")
    app.after_request(_enviar_pendientes)


# ---------------------------------------------------------------- llaves
def crear_llaves():
    """Genera una sola vez las llaves con las que se firman los avisos."""
    db = get_db()
    llaves = Vapid02()
    llaves.generate_keys()
    db.execute("INSERT INTO ajustes (clave,valor) VALUES ('vapid',%s) ON CONFLICT (clave) DO NOTHING", (llaves.private_pem().decode(),))
    db.commit()


def _llaves():
    fila = get_db().execute("SELECT valor FROM ajustes WHERE clave='vapid'").fetchone()
    return Vapid02.from_pem(fila["valor"].encode()) if fila else None


def llave_publica():
    llaves = _llaves()
    if llaves is None:
        return ""
    punto = llaves.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return urlsafe_b64encode(punto).rstrip(b"=").decode()


# ---------------------------------------------------------------- crear y enviar
def avisar(texto, url, usuarios=(), roles=(), incluir_actor=False):
    """Avisa a esas personas y a quienes tengan esos roles, menos a quien hizo la acción. No hace commit.

    El envío al celular ocurre al terminar la petición: si la transacción se deshizo, no hay aviso que enviar.
    """
    filas = get_db().execute(
        """INSERT INTO notificaciones (usuario_id,texto,url)
           SELECT id,%s,%s FROM usuarios WHERE activo AND id IS DISTINCT FROM %s AND (id = ANY(%s) OR rol = ANY(%s)) RETURNING id""",
        (texto, url, None if incluir_actor else getattr(current_user, "id", None), [u for u in usuarios if u], list(roles)),
    ).fetchall()
    g.setdefault("avisos", []).extend(f["id"] for f in filas)


def _enviar_pendientes(resp):
    ids = g.pop("avisos", None)
    if ids:
        app = current_app._get_current_object()
        app.extensions["push"].submit(_enviar, app, ids, request.host_url.rstrip("/"))
    return resp


def _enviar(app, ids, sitio):
    with app.app_context():
        try:
            filas = get_db().execute(
                """SELECT n.id, n.texto, n.url, s.id AS suscripcion, s.endpoint, s.p256dh, s.auth
                   FROM notificaciones n JOIN push_suscripciones s ON s.usuario_id = n.usuario_id WHERE n.id = ANY(%s)""",
                (ids,),
            ).fetchall()
            llaves = _llaves()
        except Exception:
            app.logger.exception("No se pudieron leer los avisos por enviar")
            return
    if llaves:
        for f in filas:
            app.extensions["push"].submit(_enviar_uno, app, llaves, f, sitio)


def _enviar_uno(app, llaves, f, sitio):
    try:
        webpush(
            {"endpoint": f["endpoint"], "keys": {"p256dh": f["p256dh"], "auth": f["auth"]}},
            json.dumps({"texto": f["texto"], "url": f["url"], "id": f["id"]}),
            vapid_private_key=llaves,
            vapid_claims={"sub": sitio if sitio.startswith("https://") else "https://example.com"},
            ttl=VIGENCIA,
            timeout=10,
            headers={"Urgency": "high"},
        )
    except WebPushException as e:
        codigo = e.response.status_code if e.response is not None else None
        if codigo in (404, 410):  # desinstaló la app o quitó el permiso
            with app.app_context():
                db = get_db()
                db.execute("DELETE FROM push_suscripciones WHERE id=%s", (f["suscripcion"],))
                db.commit()
        else:
            app.logger.warning("El servicio de avisos respondió %s", codigo)
    except Exception as e:
        app.logger.warning("No se pudo enviar un aviso: %s", type(e).__name__)


# ---------------------------------------------------------------- centro de avisos
def sin_leer():
    return get_db().execute(
        "SELECT count(*) AS n FROM notificaciones WHERE usuario_id=%s AND leida_en IS NULL", (current_user.id,)
    ).fetchone()["n"]


@bp.get("")
@requiere("cuenta")
def lista():
    db = get_db()
    rows = db.execute("SELECT * FROM notificaciones WHERE usuario_id=%s ORDER BY id DESC LIMIT 100", (current_user.id,)).fetchall()
    db.execute("UPDATE notificaciones SET leida_en=now() WHERE usuario_id=%s AND leida_en IS NULL", (current_user.id,))
    db.commit()
    return render_template("avisos.html", rows=rows, llave=llave_publica())


@bp.post("/prueba")
@requiere("cuenta")
@limiter.limit("20 per hour")
def prueba():
    db = get_db()
    fila = db.execute(
        "INSERT INTO notificaciones (usuario_id,texto,url) VALUES (%s,'Los avisos funcionan en este dispositivo.',%s) RETURNING id",
        (current_user.id, url_for("avisos.lista")),
    ).fetchone()
    db.commit()
    g.avisos = [fila["id"]]
    flash("Aviso enviado. Debería llegar en unos segundos.", "ok")
    return redirect(url_for("avisos.lista"))


# ---------------------------------------------------------------- dispositivos
def _endpoint_valido(url):
    if not isinstance(url, str) or len(url) > 1000:
        return False
    try:
        u = urlsplit(url)
        puerto = u.port
    except ValueError:
        return False
    host = u.hostname or ""
    permitido = any(host.endswith(s) if s.startswith(".") else host == s for s in SERVICIOS)
    return u.scheme == "https" and puerto in (None, 443) and not u.username and permitido


@bp.post("/suscripcion")
@requiere("cuenta")
def suscribir():
    datos = request.get_json(silent=True)
    llaves = datos.get("keys") if isinstance(datos, dict) else None
    if not isinstance(llaves, dict) or not _endpoint_valido(datos.get("endpoint")):
        abort(400)
    p256dh, auth = llaves.get("p256dh"), llaves.get("auth")
    if not all(isinstance(x, str) and 0 < len(x) <= 200 and x.isascii() for x in (p256dh, auth)):
        abort(400)
    db = get_db()
    # Si otra persona usó antes este navegador, el dispositivo pasa a ser de quien está dentro ahora.
    fila = db.execute(
        """INSERT INTO push_suscripciones (usuario_id,endpoint,p256dh,auth) VALUES (%s,%s,%s,%s)
           ON CONFLICT (endpoint) DO UPDATE SET usuario_id=EXCLUDED.usuario_id, p256dh=EXCLUDED.p256dh, auth=EXCLUDED.auth
           RETURNING id""",
        (current_user.id, datos["endpoint"], p256dh, auth),
    ).fetchone()
    db.execute(
        """DELETE FROM push_suscripciones WHERE usuario_id=%s AND id NOT IN
           (SELECT id FROM push_suscripciones WHERE usuario_id=%s ORDER BY id DESC LIMIT %s)""",
        (current_user.id, current_user.id, MAX_DISPOSITIVOS),
    )
    db.commit()
    session["dispositivo"] = fila["id"]
    return "", 204


def olvidar_dispositivo():
    """Al cerrar sesión o desactivar, este dispositivo deja de recibir avisos. No hace commit."""
    get_db().execute(
        "DELETE FROM push_suscripciones WHERE id=%s AND usuario_id=%s", (session.pop("dispositivo", None), current_user.id)
    )


@bp.post("/suscripcion/quitar")
@requiere("cuenta")
def desuscribir():
    olvidar_dispositivo()
    get_db().commit()
    return "", 204
