"""Ser voluntario: la persona envía su cédula y una selfie, y un administrador la aprueba o la rechaza."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from . import fotos, limiter
from .avisos import avisar
from .db import auditar, get_db
from .permisos import puede, requiere
from .util import form_value

bp = Blueprint("identidad", __name__)

FOTOS = {"frente": "Frente de la cédula", "reverso": "Reverso de la cédula", "selfie": "Selfie"}


def solicitudes():
    """Cuántas personas esperan respuesta (para el menú y el inicio)."""
    if not puede("usuarios.gestionar"):
        return 0
    return get_db().execute("SELECT count(*) AS n FROM usuarios WHERE solicitud_voluntario_en IS NOT NULL AND activo").fetchone()["n"]


def descartar(usuario_id):
    """Da por resuelta la solicitud de esa persona. No hace commit; después hay que llamar a limpiar()."""
    db = get_db()
    db.execute("UPDATE identificaciones SET resuelta_en=now() WHERE usuario_id=%s AND resuelta_en IS NULL", (usuario_id,))
    return db.execute(
        "UPDATE usuarios SET solicitud_voluntario_en=NULL WHERE id=%s AND solicitud_voluntario_en IS NOT NULL", (usuario_id,)
    ).rowcount > 0


def limpiar():
    """Borra las fotos de las solicitudes resueltas. Si el almacenamiento falla, se reintenta la próxima vez."""
    db = get_db()
    for f in db.execute("SELECT * FROM identificaciones WHERE resuelta_en IS NOT NULL").fetchall():
        if not fotos.borrar([f[c] for c in FOTOS]):
            break
        db.execute("DELETE FROM identificaciones WHERE id=%s", (f["id"],))
        db.commit()


# ---------------------------------------------------------------- quien quiere ser voluntario
@bp.route("/voluntario", methods=["GET", "POST"])
@requiere("cuenta")
@limiter.limit("10 per hour", methods=["POST"])
def solicitar():
    if current_user.rol != "ciudadano":
        return redirect(url_for("auth.cuenta"))
    db = get_db()
    if request.method == "POST":
        rutas = []
        try:
            # Se bloquea a la persona para que dos envíos a la vez no suban las fotos dos veces.
            db.execute("SELECT 1 FROM usuarios WHERE id=%s FOR UPDATE", (current_user.id,))
            if db.execute("SELECT 1 FROM identificaciones WHERE usuario_id=%s AND resuelta_en IS NULL", (current_user.id,)).fetchone():
                return redirect(url_for("identidad.solicitar"))
            if not request.form.get("autorizo"):
                raise ValueError("Debes autorizar el uso de las fotos para verificar tu identidad.")
            imagenes = []
            for campo, nombre in FOTOS.items():
                leidas = fotos.leer_fotos(campo)
                if not leidas:
                    raise ValueError(f"Falta la foto: {nombre.lower()}.")
                imagenes.append(leidas[0])
            for imagen in imagenes:
                rutas += fotos.guardar([imagen])
            db.execute(
                "INSERT INTO identificaciones (usuario_id,frente,reverso,selfie) VALUES (%s,%s,%s,%s)", (current_user.id, *rutas)
            )
            db.execute("UPDATE usuarios SET solicitud_voluntario_en=now() WHERE id=%s", (current_user.id,))
            auditar("pedir voluntariado y autorizar fotos de identidad", "usuario", current_user.id)
            avisar(f"{current_user.nombre} quiere ser voluntario. Revisa su identidad.", url_for("admin.usuarios"), roles=["admin"])
            db.commit()
            flash("Solicitud enviada. Te avisaremos cuando la revisen.", "ok")
            return redirect(url_for("identidad.solicitar"))
        except Exception as e:
            db.rollback()
            fotos.borrar(rutas)  # que no queden cédulas sueltas
            if not isinstance(e, ValueError):
                raise
            flash(str(e), "bad")
    pendiente = db.execute(
        "SELECT enviada_en FROM identificaciones WHERE usuario_id=%s AND resuelta_en IS NULL", (current_user.id,)
    ).fetchone()
    return render_template("voluntario.html", pendiente=pendiente)


@bp.post("/voluntario/persona")
@requiere("cuenta")
@limiter.limit("10 per hour")
def pedir_en_persona():
    """Para quien prefiere no enviar fotos de su cédula ni de su cara."""
    db = get_db()
    if db.execute(
        "UPDATE usuarios SET solicitud_voluntario_en=now() WHERE id=%s AND rol='ciudadano' AND solicitud_voluntario_en IS NULL",
        (current_user.id,),
    ).rowcount:
        auditar("pedir voluntariado en persona", "usuario", current_user.id)
        avisar(f"{current_user.nombre} quiere ser voluntario y que lo verifiquen en persona.", url_for("admin.usuarios"), roles=["admin"])
        db.commit()
        flash("Solicitud enviada. Te llamaremos para acordar dónde vernos.", "ok")
    return redirect(url_for("identidad.solicitar"))


@bp.post("/voluntario/retirar")
@requiere("cuenta")
def retirar():
    if descartar(current_user.id):
        auditar("retirar solicitud de voluntariado", "usuario", current_user.id)
        get_db().commit()
        limpiar()
        flash("Retiraste la solicitud. Si enviaste fotos, se borran.", "ok")
    return redirect(url_for("auth.cuenta"))


# ---------------------------------------------------------------- quien revisa
def _pendiente(id):
    fila = get_db().execute(
        """SELECT i.*, u.nombre, u.email, u.telefono FROM identificaciones i JOIN usuarios u ON u.id = i.usuario_id
           WHERE i.id=%s AND i.resuelta_en IS NULL""", (id,)
    ).fetchone()
    if fila is None:
        abort(404)
    return fila


@bp.get("/admin/voluntarios/<int:id>")
@requiere("usuarios.gestionar")
def revisar(id):
    fila = _pendiente(id)
    auditar("ver fotos de identidad", "usuario", fila["usuario_id"])
    get_db().commit()
    return render_template("revisar_voluntario.html", solicitud=fila, fotos=FOTOS)


@bp.get("/admin/voluntarios/<int:id>/<cual>")
@requiere("usuarios.gestionar")
def foto(id, cual):
    if cual not in FOTOS:
        abort(404)
    r = fotos.mostrar(_pendiente(id)[cual])
    r.headers["Cache-Control"] = "no-store"
    return r


@bp.post("/admin/voluntarios/<int:id>")
@requiere("usuarios.gestionar")
def resolver(id):
    db = get_db()
    s = _pendiente(id)
    uid = s["usuario_id"]
    decision = request.form.get("decision")
    if decision not in ("aprobar", "rechazar"):
        abort(400)
    try:
        motivo = form_value("motivo")[:300] if decision == "rechazar" else ""
    except ValueError as e:
        flash(str(e), "bad")
        return redirect(url_for("identidad.revisar", id=id))
    u = db.execute("SELECT rol FROM usuarios WHERE id=%s FOR UPDATE", (uid,)).fetchone()
    _pendiente(id)  # por si otra persona la resolvió mientras tanto
    if decision == "aprobar":
        rol = "voluntario" if u["rol"] == "ciudadano" else u["rol"]
        db.execute("UPDATE usuarios SET rol=%s, verificado_en=now(), verificado_por=%s WHERE id=%s", (rol, current_user.id, uid))
        auditar("aprobar voluntario", "usuario", uid, {"rol": u["rol"]}, {"rol": rol})
        avisar("¡Ya eres voluntario de ZonaCero! Desde ahora recibirás las emergencias.", url_for("auth.inicio"), [uid])
    else:
        auditar("rechazar voluntario", "usuario", uid, despues={"motivo": motivo})
        avisar(f"No pudimos aprobar tu solicitud de voluntario. Motivo: {motivo}", url_for("identidad.solicitar"), [uid])
    descartar(uid)
    db.commit()
    limpiar()
    flash(f"{s['nombre']} ya es voluntario." if decision == "aprobar" else "Solicitud rechazada.", "ok")
    return redirect(url_for("admin.usuarios"))


@bp.post("/admin/usuarios/<int:id>/en-persona")
@requiere("usuarios.gestionar")
def verificar_en_persona(id):
    db = get_db()
    if not request.form.get("vi_documento"):
        flash("Confirma que viste su documento en persona.", "bad")
        return redirect(url_for("admin.usuarios"))
    u = db.execute("SELECT nombre FROM usuarios WHERE id=%s AND rol='ciudadano' AND activo FOR UPDATE", (id,)).fetchone()
    if u:
        db.execute("UPDATE usuarios SET rol='voluntario', verificado_en=now(), verificado_por=%s WHERE id=%s", (current_user.id, id))
        descartar(id)
        auditar("verificar en persona", "usuario", id, {"rol": "ciudadano"}, {"rol": "voluntario"})
        avisar("¡Ya eres voluntario de ZonaCero! Desde ahora recibirás las emergencias.", url_for("auth.inicio"), [id])
        db.commit()
        limpiar()
        flash(f"{u['nombre']} ya es voluntario.", "ok")
    return redirect(url_for("admin.usuarios"))


@bp.post("/admin/usuarios/<int:id>/descartar")
@requiere("usuarios.gestionar")
def descartar_solicitud(id):
    """Solo para quien pidió verse en persona: las que traen fotos se responden con un motivo."""
    db = get_db()
    con_fotos = db.execute("SELECT 1 FROM identificaciones WHERE usuario_id=%s AND resuelta_en IS NULL", (id,)).fetchone()
    if not con_fotos and descartar(id):
        auditar("rechazar voluntario", "usuario", id)
        avisar("Tu solicitud de voluntario no fue aprobada. Puedes volver a intentarlo.", url_for("identidad.solicitar"), [id])
        db.commit()
        flash("Solicitud descartada.", "ok")
    return redirect(url_for("admin.usuarios"))
