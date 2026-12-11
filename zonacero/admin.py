"""Usuarios y auditoría (solo administradores)."""
import hashlib
import secrets

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import identidad
from .avisos import avisar
from .db import auditar, get_db
from .permisos import ROLES, requiere
from .util import buscado

bp = Blueprint("admin", __name__, url_prefix="/admin")
POR_PAGINA = 50


@bp.get("/usuarios")
@requiere("usuarios.gestionar")
def usuarios():
    q = buscado()
    rows = get_db().execute(
        """SELECT u.id,u.nombre,u.email,u.telefono,u.rol,u.activo,u.verificado_en,u.solicitud_voluntario_en,
                  u.totp_secreto IS NOT NULL AS doble, i.id AS identificacion FROM usuarios u
           LEFT JOIN identificaciones i ON i.usuario_id = u.id AND i.resuelta_en IS NULL
           WHERE u.nombre ILIKE %s OR u.email ILIKE %s
           ORDER BY u.solicitud_voluntario_en NULLS LAST, u.nombre, u.id""",
        (f"%{q}%",) * 2,
    ).fetchall()
    return render_template("usuarios.html", rows=rows, q=q)


def _bloquear(id):
    """Bloquea al usuario y a los administradores, para que dos cambios a la vez no dejen el sistema sin ninguno."""
    filas = get_db().execute(
        "SELECT id,nombre,rol,activo,verificado_en FROM usuarios WHERE id=%s OR (rol='admin' AND activo) ORDER BY id FOR UPDATE",
        (id,),
    ).fetchall()
    fila = next((f for f in filas if f["id"] == id), None)
    if fila is None:
        abort(404)
    admins = [f["id"] for f in filas if f["rol"] == "admin" and f["activo"]]
    return fila, admins == [id]


@bp.post("/usuarios/<int:id>/rol")
@requiere("usuarios.gestionar")
def cambiar_rol(id):
    db = get_db()
    rol = request.form.get("rol")
    if rol not in ROLES:
        abort(400)
    fila, es_ultimo_admin = _bloquear(id)
    if es_ultimo_admin and rol != "admin":
        flash("No puedes quitar el último administrador. Nombra otro primero.", "bad")
    elif fila["rol"] == "ciudadano" and rol != "ciudadano" and not fila["verificado_en"]:
        flash(f"Falta verificar la identidad de {fila['nombre']}: debe enviar sus fotos, o verifícala en persona.", "bad")
    elif rol != fila["rol"]:
        db.execute("UPDATE usuarios SET rol=%s WHERE id=%s", (rol, id))
        identidad.descartar(id)
        auditar("cambiar rol", "usuario", id, {"rol": fila["rol"]}, {"rol": rol})
        avisar(f"Tu rol en ZonaCero ahora es {ROLES[rol].lower()}.", url_for("auth.cuenta"), [id])
        db.commit()
        identidad.limpiar()
        flash(f"{fila['nombre']} ahora tiene el rol {ROLES[rol].lower()}.", "ok")
    return redirect(url_for("admin.usuarios"))


@bp.post("/usuarios/<int:id>/estado")
@requiere("usuarios.gestionar")
def cambiar_estado(id):
    db = get_db()
    # El estado deseado viaja en el formulario: repetir el envío no lo invierte.
    activo = request.form.get("activo") == "1"
    fila, es_ultimo_admin = _bloquear(id)
    if es_ultimo_admin and not activo:
        flash("No puedes suspender al último administrador.", "bad")
    elif fila["activo"] != activo:
        db.execute("UPDATE usuarios SET activo=%s, sesion_version=sesion_version+1 WHERE id=%s", (activo, id))
        auditar("reactivar" if activo else "suspender", "usuario", id, {"activo": fila["activo"]}, {"activo": activo})
        db.commit()
        flash(f"Cuenta de {fila['nombre']} {'reactivada' if activo else 'suspendida'}.", "ok")
    return redirect(url_for("admin.usuarios"))


@bp.post("/usuarios/<int:id>/enlace")
@requiere("usuarios.gestionar")
def enlace_clave(id):
    db = get_db()
    fila, _ = _bloquear(id)
    token = secrets.token_urlsafe(32)
    db.execute("UPDATE enlaces_clave SET usado_en=now() WHERE usuario_id=%s AND usado_en IS NULL", (id,))
    db.execute(
        "INSERT INTO enlaces_clave (token_hash,usuario_id,expira_en) VALUES (%s,%s,now() + interval '1 hour')",
        (hashlib.sha256(token.encode()).hexdigest(), id),
    )
    auditar("generar enlace de contraseña", "usuario", id)
    db.commit()
    # Se muestra una sola vez: en la base solo queda su huella.
    return render_template("enlace.html", usuario=fila, enlace=url_for("auth.restablecer", token=token, _external=True))


@bp.get("/auditoria")
@requiere("auditoria.ver")
def auditoria():
    pagina = min(max(request.args.get("p", 1, type=int), 1), 100000)
    rows = get_db().execute(
        """SELECT a.*, u.nombre FROM auditoria a LEFT JOIN usuarios u ON u.id = a.usuario_id
           ORDER BY a.id DESC LIMIT %s OFFSET %s""",
        (POR_PAGINA + 1, (pagina - 1) * POR_PAGINA),
    ).fetchall()
    return render_template("auditoria.html", rows=rows[:POR_PAGINA], pagina=pagina, hay_mas=len(rows) > POR_PAGINA)
