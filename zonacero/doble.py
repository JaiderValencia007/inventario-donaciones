"""Doble ingreso: contraseña más un código del celular (TOTP), con códigos de recuperación."""
import base64
import hashlib
import secrets
import time

import segno
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.hashes import SHA1
from cryptography.hazmat.primitives.twofactor import InvalidToken as CodigoMalo
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user
from werkzeug.security import check_password_hash

from . import limiter
from .avisos import avisar
from .db import auditar, get_db
from .permisos import publico, requiere

bp = Blueprint("doble", __name__)

PASO = 30
CODIGOS = 8
ESPERA = 300  # segundos para escribir el código después de la contraseña


# ---------------------------------------------------------------- criptografía
def _cofre():
    clave = hashlib.sha256(b"doble-ingreso:" + current_app.config["SECRET_KEY"].encode()).digest()
    return Fernet(base64.urlsafe_b64encode(clave))


def _totp(secreto):
    # SHA1, 6 dígitos y 30 s: lo único que entienden todas las apps de códigos.
    return TOTP(base64.b32decode(secreto), 6, SHA1(), PASO)  # noqa: S303


def _paso_valido(secreto, codigo):
    """Número del intervalo al que corresponde el código, o None. Tolera un intervalo de diferencia de reloj."""
    ahora = int(time.time()) // PASO
    for paso in (ahora, ahora - 1, ahora + 1):
        try:
            _totp(secreto).verify(codigo.encode(), paso * PASO)
            return paso
        except CodigoMalo:
            pass
    return None


def _limpio(codigo):
    return "".join(c for c in codigo.lower() if c.isascii() and c.isalnum())


def _huella(codigo):
    return hashlib.sha256(codigo.encode()).hexdigest()


def comprobar(fila, codigo):
    """Comprueba y gasta un código del celular o de recuperación. No hace commit."""
    db, codigo = get_db(), _limpio(codigo)
    if len(codigo) == 6 and codigo.isdigit():
        try:
            paso = _paso_valido(_cofre().decrypt(fila["totp_secreto"].encode()).decode(), codigo)
        except InvalidToken:  # cambió SECRET_KEY: solo sirven los códigos de recuperación
            current_app.logger.error("No se pudo descifrar el doble ingreso de un usuario")
            return False
        return paso is not None and db.execute(
            "UPDATE usuarios SET totp_ultimo=%s WHERE id=%s AND totp_ultimo < %s", (paso, fila["id"], paso)
        ).rowcount == 1
    return db.execute(
        "DELETE FROM codigos_recuperacion WHERE usuario_id=%s AND huella=%s", (fila["id"], _huella(codigo))
    ).rowcount == 1


def _crear_codigos(uid):
    db = get_db()
    codigos = [base64.b32encode(secrets.token_bytes(10)).decode().lower() for _ in range(CODIGOS)]
    db.execute("DELETE FROM codigos_recuperacion WHERE usuario_id=%s", (uid,))
    for c in codigos:
        db.execute("INSERT INTO codigos_recuperacion (usuario_id,huella) VALUES (%s,%s)", (uid, _huella(c)))
    return ["-".join(c[i:i + 4] for i in range(0, 16, 4)) for c in codigos]


def quitar(uid):
    """Desactiva el doble ingreso y cierra las sesiones. No hace commit."""
    db = get_db()
    db.execute("UPDATE usuarios SET totp_secreto=NULL, totp_ultimo=0, sesion_version=sesion_version+1 WHERE id=%s", (uid,))
    db.execute("DELETE FROM codigos_recuperacion WHERE usuario_id=%s", (uid,))


def obligatorio():
    """Los administradores ven cédulas y cambian roles: en producción no pueden trabajar sin doble ingreso."""
    return current_app.config["DOBLE_OBLIGATORIO"] and current_user.rol == "admin"


# ---------------------------------------------------------------- entrar
def pedir_codigo(fila, siguiente):
    """La contraseña estuvo bien: falta el código. Todavía no hay sesión."""
    session.clear()
    session["falta_codigo"] = {"id": fila["id"], "v": fila["sesion_version"], "hasta": int(time.time()) + ESPERA, "next": siguiente}
    return redirect(url_for("doble.codigo"))


@bp.route("/entrar/codigo", methods=["GET", "POST"])
@publico
@limiter.limit("30 per 15 minutes", methods=["POST"])
def codigo():
    from .auth import anotar_fallo, destino_seguro, iniciar_sesion
    espera = session.get("falta_codigo")
    if current_user.is_authenticated or not espera or espera["hasta"] < time.time():
        session.pop("falta_codigo", None)
        return redirect(url_for("auth.login"))
    if request.method == "POST":
        db = get_db()
        fila = db.execute(
            """SELECT *, COALESCE(bloqueado_hasta > now(), FALSE) AS bloqueado FROM usuarios
               WHERE id=%s AND sesion_version=%s AND activo AND totp_secreto IS NOT NULL FOR UPDATE""",
            (espera["id"], espera["v"]),
        ).fetchone()
        if fila is None or fila["bloqueado"]:
            session.pop("falta_codigo", None)
            flash("No pudimos iniciar sesión. Espera 15 minutos y vuelve a intentarlo.", "bad")
            return redirect(url_for("auth.login"))
        if comprobar(fila, request.form.get("codigo", "")):
            db.execute("UPDATE usuarios SET fallos_login=0, bloqueado_hasta=NULL WHERE id=%s", (fila["id"],))
            db.commit()
            iniciar_sesion(fila)
            return redirect(destino_seguro(espera["next"]))
        anotar_fallo(fila["id"])
        db.commit()
        flash("El código no es correcto o ya se usó. Espera a que cambie y escríbelo de nuevo.", "bad")
    return render_template("codigo.html")


# ---------------------------------------------------------------- configurarlo
def _mi_fila():
    return get_db().execute("SELECT * FROM usuarios WHERE id=%s FOR UPDATE", (current_user.id,)).fetchone()


@bp.route("/cuenta/doble", methods=["GET", "POST"])
@requiere("cuenta")
@limiter.limit("30 per hour", methods=["POST"])
def configurar():
    if current_user.doble:
        return redirect(url_for("auth.cuenta"))
    from .auth import iniciar_sesion
    secreto = session.get("secreto_nuevo")
    if not secreto:
        secreto = session["secreto_nuevo"] = base64.b32encode(secrets.token_bytes(20)).decode()
    if request.method == "POST":
        db, fila = get_db(), _mi_fila()
        paso = _paso_valido(secreto, _limpio(request.form.get("codigo", "")))
        if not check_password_hash(fila["password_hash"], request.form.get("clave", "")):
            flash("La contraseña no es correcta.", "bad")
        elif paso is None:
            flash("El código no es correcto. Escribe el que se ve ahora en tu app.", "bad")
        elif fila["totp_secreto"] is None:
            # Cierra las demás sesiones: entraron sin código.
            db.execute(
                "UPDATE usuarios SET totp_secreto=%s, totp_ultimo=%s, sesion_version=sesion_version+1 WHERE id=%s",
                (_cofre().encrypt(secreto.encode()).decode(), paso, fila["id"]),
            )
            codigos = _crear_codigos(fila["id"])
            auditar("activar doble ingreso", "usuario", fila["id"])
            db.commit()
            iniciar_sesion(db.execute("SELECT * FROM usuarios WHERE id=%s", (fila["id"],)).fetchone())
            return render_template("codigos.html", codigos=codigos)
    enlace = _totp(secreto).get_provisioning_uri(current_user.email, "ZonaCero")
    return render_template("doble.html", secreto=secreto, enlace=enlace, qr=segno.make(enlace, error="m").svg_data_uri(scale=5, border=4))


@bp.post("/cuenta/doble/codigos")
@requiere("cuenta")
@limiter.limit("20 per hour")
def nuevos_codigos():
    fila = _mi_fila()
    if fila["totp_secreto"] is None:
        abort(404)
    if not comprobar(fila, request.form.get("codigo", "")):
        flash("El código no es correcto o ya se usó.", "bad")
        return redirect(url_for("auth.cuenta"))
    codigos = _crear_codigos(fila["id"])
    auditar("renovar códigos de recuperación", "usuario", fila["id"])
    get_db().commit()
    return render_template("codigos.html", codigos=codigos)


@bp.post("/admin/usuarios/<int:id>/doble")
@requiere("usuarios.gestionar")
def quitar_a_otro(id):
    """Para quien perdió el celular y los códigos."""
    if id == current_user.id:
        abort(403)
    db = get_db()
    u = db.execute("SELECT nombre FROM usuarios WHERE id=%s AND totp_secreto IS NOT NULL FOR UPDATE", (id,)).fetchone()
    if u:
        quitar(id)
        auditar("quitar doble ingreso", "usuario", id)
        avisar("Un administrador quitó el doble ingreso de tu cuenta. Si no lo pediste, avísale.", url_for("auth.cuenta"), [id])
        db.commit()
        flash(f"{u['nombre']} ya puede entrar solo con su contraseña y activar el doble ingreso otra vez.", "ok")
    return redirect(url_for("admin.usuarios"))
