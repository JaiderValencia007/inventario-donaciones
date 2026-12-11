"""Cuentas: registro, inicio de sesión, perfil y recuperación de contraseña."""
import hashlib
import re

import psycopg
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from flask_login import UserMixin, current_user, login_user, logout_user
from werkzeug.security import check_password_hash, generate_password_hash

from . import limiter, login_manager
from . import avisos, panel
from .db import auditar, get_db
from .permisos import publico, puede, requiere
from .util import form_value

bp = Blueprint("auth", __name__)

CONSENTIMIENTO = "2026-12-c"  # cambiar cuando cambie templates/privacidad.html
MIN_CLAVE = 10
MAX_FALLOS = 5
# Se compara contra esto si el correo no existe, para que la respuesta tarde lo mismo.
_HASH_FALSO = generate_password_hash("ninguna-clave-real")


class Usuario(UserMixin):
    def __init__(self, fila):
        self.id = fila["id"]
        self.nombre = fila["nombre"]
        self.email = fila["email"]
        self.telefono = fila["telefono"]
        self.rol = fila["rol"]
        self.solicitud_voluntario_en = fila["solicitud_voluntario_en"]
        self.sesion_version = fila["sesion_version"]

    def get_id(self):
        return f"{self.id}:{self.sesion_version}"


@login_manager.user_loader
def cargar(clave):
    """Se consulta en cada petición: suspender o cambiar el rol tiene efecto inmediato."""
    try:
        uid, version = map(int, clave.split(":"))
    except ValueError:
        return None
    fila = get_db().execute(
        "SELECT * FROM usuarios WHERE id=%s AND sesion_version=%s AND activo", (uid, version)
    ).fetchone()
    return Usuario(fila) if fila else None


def validar_clave():
    # La contraseña no se recorta: los espacios son parte de ella.
    clave = request.form.get("clave", "")
    if not MIN_CLAVE <= len(clave) <= 200:
        raise ValueError(f"La contraseña debe tener al menos {MIN_CLAVE} caracteres.")
    if clave != request.form.get("clave2", ""):
        raise ValueError("Las contraseñas no coinciden.")
    return clave


def cambiar_clave(uid, clave):
    db = get_db()
    db.execute(
        "UPDATE usuarios SET password_hash=%s, sesion_version=sesion_version+1, fallos_login=0, bloqueado_hasta=NULL WHERE id=%s",
        (generate_password_hash(clave), uid),
    )
    # Los demás dispositivos quedan sin sesión y sin avisos.
    db.execute("DELETE FROM push_suscripciones WHERE usuario_id=%s", (uid,))
    # Cualquier enlace de recuperación pendiente deja de servir.
    db.execute("UPDATE enlaces_clave SET usado_en=now() WHERE usuario_id=%s AND usado_en IS NULL", (uid,))


def iniciar_sesion(fila):
    session.clear()
    session.permanent = True
    login_user(Usuario(fila))


def destino_seguro(url):
    """Solo rutas internas, para que nadie use el login para redirigir a otro sitio."""
    if url and re.fullmatch(r"/(?![/\\])[^\\\x00-\x1f]*", url):
        return url
    return url_for("auth.inicio")


@bp.get("/")
@requiere("cuenta")
def inicio():
    return panel.mostrar() if puede("inventario.ver") else redirect(url_for("emergencias.mapa"))


@bp.route("/entrar", methods=["GET", "POST"])
@publico
@limiter.limit("60 per 15 minutes", methods=["POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("auth.inicio"))
    if request.method == "POST":
        db = get_db()
        email = request.form.get("email", "").replace("\x00", "").strip().lower()
        fila = db.execute(
            "SELECT *, COALESCE(bloqueado_hasta > now(), FALSE) AS bloqueado FROM usuarios WHERE email=%s", (email,)
        ).fetchone()
        clave_ok = check_password_hash(fila["password_hash"] if fila else _HASH_FALSO, request.form.get("clave", ""))
        if fila and clave_ok and fila["activo"] and not fila["bloqueado"]:
            db.execute("UPDATE usuarios SET fallos_login=0, bloqueado_hasta=NULL WHERE id=%s", (fila["id"],))
            db.commit()
            iniciar_sesion(fila)
            return redirect(destino_seguro(request.args.get("next")))
        if fila and not clave_ok and not fila["bloqueado"]:
            db.execute(
                """UPDATE usuarios SET
                     bloqueado_hasta = CASE WHEN fallos_login + 1 >= %(m)s THEN now() + interval '15 minutes' END,
                     fallos_login = CASE WHEN fallos_login + 1 >= %(m)s THEN 0 ELSE fallos_login + 1 END
                   WHERE id=%(id)s""",
                {"m": MAX_FALLOS, "id": fila["id"]},
            )
            db.commit()
        # Un solo mensaje para todos los casos: no revela qué correos tienen cuenta.
        flash(f"No pudimos iniciar sesión. Revisa el correo y la contraseña; tras {MAX_FALLOS} intentos fallidos hay que esperar 15 minutos.", "bad")
    return render_template("login.html")


@bp.post("/salir")
@requiere("cuenta")
def salir():
    avisos.olvidar_dispositivo()
    get_db().commit()
    logout_user()
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/registro", methods=["GET", "POST"])
@publico
@limiter.limit("30 per hour", methods=["POST"])
def registro():
    if current_user.is_authenticated:
        return redirect(url_for("auth.inicio"))
    if request.method == "POST":
        db = get_db()
        try:
            nombre = form_value("nombre")[:100]
            email = form_value("correo").lower()
            if len(email) > 200 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                raise ValueError("El correo no es válido.")
            telefono = form_value("teléfono")
            if not re.fullmatch(r"\+?[0-9 ]{7,15}", telefono):
                raise ValueError("El teléfono debe tener entre 7 y 15 dígitos.")
            clave = validar_clave()
            if not request.form.get("acepto"):
                raise ValueError("Debes aceptar el tratamiento de datos para crear la cuenta.")
            fila = db.execute(
                """INSERT INTO usuarios (nombre,email,telefono,password_hash,consentimiento_en,consentimiento_version,solicitud_voluntario_en)
                   VALUES (%s,%s,%s,%s,now(),%s,CASE WHEN %s THEN now() END) RETURNING *""",
                (nombre, email, telefono, generate_password_hash(clave), CONSENTIMIENTO, bool(request.form.get("voluntario"))),
            ).fetchone()
            auditar("registrarse", "usuario", fila["id"], despues={"nombre": nombre, "email": email}, usuario_id=fila["id"])
            db.commit()
            iniciar_sesion(fila)
            flash("Cuenta creada. Te damos la bienvenida a ZonaCero.", "ok")
            return redirect(url_for("auth.cuenta"))
        except psycopg.errors.UniqueViolation:
            db.rollback()
            flash("Ya existe una cuenta con ese correo.", "bad")
        except ValueError as e:
            flash(str(e), "bad")
    return render_template("registro.html", form=request.form, min_clave=MIN_CLAVE)


@bp.get("/privacidad")
@publico
def privacidad():
    return render_template("privacidad.html", version=CONSENTIMIENTO)


@bp.get("/cuenta")
@requiere("cuenta")
def cuenta():
    return render_template("cuenta.html", min_clave=MIN_CLAVE)


@bp.post("/cuenta/voluntario")
@requiere("cuenta")
def pedir_voluntario():
    db = get_db()
    hecho = db.execute(
        "UPDATE usuarios SET solicitud_voluntario_en=now() WHERE id=%s AND rol='ciudadano' AND solicitud_voluntario_en IS NULL",
        (current_user.id,),
    )
    if hecho.rowcount:
        auditar("pedir voluntariado", "usuario", current_user.id)
        db.commit()
        flash("Solicitud enviada. Un administrador la revisará.", "ok")
    return redirect(url_for("auth.cuenta"))


@bp.post("/cuenta/clave")
@requiere("cuenta")
@limiter.limit("20 per hour")
def nueva_clave():
    db = get_db()
    fila = db.execute("SELECT * FROM usuarios WHERE id=%s", (current_user.id,)).fetchone()
    try:
        if not check_password_hash(fila["password_hash"], request.form.get("actual", "")):
            raise ValueError("La contraseña actual no es correcta.")
        cambiar_clave(fila["id"], validar_clave())
        auditar("cambiar contraseña", "usuario", fila["id"])
        db.commit()
        iniciar_sesion(db.execute("SELECT * FROM usuarios WHERE id=%s", (fila["id"],)).fetchone())
        flash("Contraseña cambiada. Se cerró la sesión en tus otros dispositivos.", "ok")
    except ValueError as e:
        flash(str(e), "bad")
    return redirect(url_for("auth.cuenta"))


@bp.route("/restablecer/<token>", methods=["GET", "POST"])
@publico
@limiter.limit("60 per hour")
def restablecer(token):
    db = get_db()
    enlace = db.execute(
        "SELECT * FROM enlaces_clave WHERE token_hash=%s AND usado_en IS NULL AND expira_en > now() FOR UPDATE",
        (hashlib.sha256(token.encode()).hexdigest(),),
    ).fetchone()
    if enlace is None:
        abort(404)
    if request.method == "POST":
        try:
            cambiar_clave(enlace["usuario_id"], validar_clave())
            auditar("restablecer contraseña", "usuario", enlace["usuario_id"], usuario_id=enlace["usuario_id"])
            db.commit()
            flash("Contraseña cambiada. Ya puedes entrar.", "ok")
            return redirect(url_for("auth.login"))
        except ValueError as e:
            flash(str(e), "bad")
    return render_template("restablecer.html", min_clave=MIN_CLAVE)
