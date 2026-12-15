"""ZonaCero · gestión de ayudas (Flask + Postgres)."""
import mimetypes
import os
from datetime import timedelta

from flask import Flask, render_template
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager, current_user
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("text/javascript", ".js")

login_manager = LoginManager()
csrf = CSRFProtect()
limiter = Limiter(get_remote_address)

ERRORES = {
    400: "La página expiró o la solicitud no es válida. Vuelve atrás, recarga e intenta de nuevo.",
    403: "Tu cuenta no tiene permiso para ver esto.",
    404: "No encontramos lo que buscas.",
    413: "Las fotos pesan demasiado. Sube menos a la vez.",
    503: "El servicio de fotos no responde. Intenta en un momento.",
    429: "Demasiados intentos. Espera un rato y vuelve a probar.",
}


def create_app(config=None):
    app = Flask(__name__, template_folder="../templates", static_folder="../static")
    produccion = "RENDER" in os.environ
    app.config.update(
        SECRET_KEY=os.environ["SECRET_KEY"] if produccion else os.environ.get("SECRET_KEY", "dev-zonacero"),
        DATABASE_URL=os.environ["DATABASE_URL"] if produccion
        else os.environ.get("DATABASE_URL", "postgresql://zonacero:zonacero@127.0.0.1:5433/zonacero"),
        PRODUCCION=produccion,
        SESSION_COOKIE_SECURE=produccion,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=14),
        MAX_CONTENT_LENGTH=40 * 1024 * 1024,  # hasta 5 fotos de celular
        SUPABASE_URL=os.environ.get("SUPABASE_URL", "").strip(),
        SUPABASE_SECRET_KEY=os.environ.get("SUPABASE_SECRET_KEY", "").strip(),
        WTF_CSRF_TIME_LIMIT=None,  # dura lo que la sesión
        RESPONSABLE_DATOS=os.environ.get("RESPONSABLE_DATOS", "").strip(),
        CONTACTO_DATOS=os.environ.get("CONTACTO_DATOS", "").strip(),
        DOBLE_OBLIGATORIO=produccion,
        RATELIMIT_STORAGE_URI="memory://",
    )
    app.config.update(config or {})
    if produccion:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    from . import admin, auth, avisos, certificados, cli, db, doble, donar, emergencias, familias, identidad, inventario, movimientos, ofrecidas, permisos, util

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)
    for modulo in (auth, admin, doble, identidad, avisos, donar, ofrecidas, certificados, inventario, movimientos, familias, emergencias):
        app.register_blueprint(modulo.bp)
    avisos.init_app(app)
    cli.init_app(app)

    app.before_request(permisos.verificar_acceso)
    app.before_request(emergencias.revisar_cada_minuto)
    app.jinja_env.globals.update(
        estado_vencimiento=util.estado_vencimiento, val=util.val, puede=permisos.puede, ROLES=permisos.ROLES,
        TIPOS=movimientos.TIPOS, ESTADOS=movimientos.ESTADOS, pendientes=movimientos.pendientes,
        EMERGENCIAS=emergencias, por_verificar=emergencias.por_verificar,
        solicitudes=identidad.solicitudes, certificados_por_revisar=certificados.por_revisar, sin_leer=avisos.sin_leer, llave_publica=avisos.llave_publica,
        por_recoger=ofrecidas.por_recoger, etapa_donacion=ofrecidas.etapa,
    )
    app.jinja_env.filters.update(unid=util.unid, num=util.num, hora=util.hora, dia=util.dia, hace=util.hace)

    @app.get("/healthz")
    @permisos.publico
    def healthz():
        return "ok"

    @app.get("/sw.js")  # desde la raíz, para que cubra todo el sitio
    @permisos.publico
    def sw():
        resp = app.send_static_file("sw.js")
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    # Solo corre código propio: si alguien lograra meter un script en un texto, el navegador no lo ejecuta.
    csp = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'; "
        f"img-src 'self' data: blob: https://tile.openstreetmap.org {app.config['SUPABASE_URL'].rstrip('/')}"
    )

    @app.after_request
    def cabeceras(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"  # OpenStreetMap exige saber el sitio
        resp.headers["Permissions-Policy"] = "geolocation=(self), camera=(), microphone=()"
        resp.headers["Content-Security-Policy"] = csp
        if produccion:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000"
        if resp.mimetype == "text/html":
            resp.headers["Cache-Control"] = "no-store"  # celulares compartidos: nada queda en caché
        return resp

    for codigo, texto in ERRORES.items():
        app.register_error_handler(
            codigo, lambda _e, c=codigo, t=texto: (render_template("error.html", codigo=c, texto=t), c)
        )
    return app
