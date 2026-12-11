"""Certificados de los voluntarios (primeros auxilios, rescate…): otra persona los comprueba, y tienen vencimiento."""
from datetime import timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from . import fotos, limiter
from .avisos import avisar
from .db import auditar, get_db
from .permisos import PERMISOS, puede, requiere
from .util import dia, fecha, form_value, hoy, opcion

bp = Blueprint("certificados", __name__, url_prefix="/certificados")

TIPOS = ["Primeros auxilios", "Brigada de emergencias", "Búsqueda y rescate", "Bombero", "Enfermería", "Medicina", "Psicología"]
MAXIMO = 10
DIAS_AVISO = 30


def por_revisar():
    """Cuántos esperan respuesta (para el menú). Los propios los revisa otra persona."""
    if not puede("certificados.revisar"):
        return 0
    return get_db().execute(
        "SELECT count(*) AS n FROM certificados WHERE estado='pendiente' AND usuario_id <> %s", (current_user.id,)
    ).fetchone()["n"]


def vigentes():
    """Los certificados comprobados y sin vencer de cada persona: {usuario_id: [tipos]}."""
    personas = {}
    for f in get_db().execute(
        """SELECT DISTINCT usuario_id, tipo FROM certificados WHERE estado='aprobado' AND (vence IS NULL OR vence >= %s)
           ORDER BY 1, 2""", (hoy(),)
    ).fetchall():
        personas.setdefault(f["usuario_id"], []).append(f["tipo"])
    return personas


def avisar_vencimientos():
    """Avisa una vez antes de que venza y otra cuando vence. No hace commit."""
    db = get_db()
    for nivel, hasta in ((2, hoy() - timedelta(days=1)), (1, hoy() + timedelta(days=DIAS_AVISO))):
        for c in db.execute(
            "UPDATE certificados SET avisado=%s WHERE estado='aprobado' AND avisado < %s AND vence <= %s RETURNING *", (nivel, nivel, hasta)
        ).fetchall():
            texto = f"Tu certificado de {c['tipo'].lower()} " + ("ya venció." if nivel == 2 else f"vence: {dia(c['vence'])}.")
            avisar(f"{texto} Sube el nuevo cuando lo tengas.", url_for("certificados.mios"), [c["usuario_id"]], incluir_actor=True)


def limpiar():
    """Borra las fotos de los certificados ya resueltos. Si el almacenamiento falla, se reintenta la próxima vez."""
    db = get_db()
    for c in db.execute("SELECT id,foto FROM certificados WHERE estado <> 'pendiente' AND foto IS NOT NULL").fetchall():
        if not fotos.borrar([c["foto"]]):
            break
        db.execute("UPDATE certificados SET foto=NULL WHERE id=%s", (c["id"],))
        db.commit()


# ---------------------------------------------------------------- quien los tiene
@bp.route("", methods=["GET", "POST"])
@requiere("emergencias.responder")
@limiter.limit("20 per hour", methods=["POST"])
def mios():
    db = get_db()
    if request.method == "POST":
        rutas = []
        try:
            tipo, entidad = form_value("tipo", opcion(TIPOS)), form_value("entidad")[:100]
            vence = None if request.form.get("no_vence") else form_value("vence", fecha)
            if vence and vence < hoy():
                raise ValueError("Ese certificado ya venció.")
            db.execute("SELECT 1 FROM usuarios WHERE id=%s FOR UPDATE", (current_user.id,))
            total = db.execute(
                "SELECT count(*) AS n FROM certificados WHERE usuario_id=%s AND estado <> 'descartado'", (current_user.id,)
            ).fetchone()["n"]
            if total >= MAXIMO:
                raise ValueError("Ya tienes muchos certificados. Quita alguno primero.")
            imagenes = fotos.leer_fotos("foto")[:1]
            if not imagenes:
                raise ValueError("Falta la foto del certificado.")
            rutas = fotos.guardar(imagenes)
            id = db.execute(
                "INSERT INTO certificados (usuario_id,tipo,entidad,vence,foto) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                (current_user.id, tipo, entidad, vence, rutas[0]),
            ).fetchone()["id"]
            auditar("enviar certificado", "certificado", id, despues={"tipo": tipo, "vence": vence})
            avisar(f"{current_user.nombre} envió un certificado de {tipo.lower()}.", url_for("certificados.lista"), roles=PERMISOS["certificados.revisar"])
            db.commit()
            flash("Certificado enviado. Te avisaremos cuando lo revisen.", "ok")
            return redirect(url_for("certificados.mios"))
        except Exception as e:
            db.rollback()
            fotos.borrar(rutas)
            if not isinstance(e, ValueError):
                raise
            flash(str(e), "bad")
    rows = db.execute(
        "SELECT * FROM certificados WHERE usuario_id=%s AND estado <> 'descartado' ORDER BY id DESC", (current_user.id,)
    ).fetchall()
    return render_template("certificados.html", rows=rows, tipos=TIPOS, hoy=hoy(), pronto=hoy() + timedelta(days=DIAS_AVISO))


@bp.post("/<int:id>/quitar")
@requiere("emergencias.responder")
def quitar(id):
    db = get_db()
    if db.execute(
        "UPDATE certificados SET estado='descartado' WHERE id=%s AND usuario_id=%s AND estado <> 'descartado'", (id, current_user.id)
    ).rowcount:
        auditar("quitar certificado", "certificado", id)
        db.commit()
        limpiar()
        flash("Certificado quitado.", "ok")
    return redirect(url_for("certificados.mios"))


# ---------------------------------------------------------------- quien los revisa
def _pendiente(id):
    c = get_db().execute("SELECT * FROM certificados WHERE id=%s AND estado='pendiente' FOR UPDATE", (id,)).fetchone()
    if c is None:
        abort(404)
    if c["usuario_id"] == current_user.id:
        abort(403)
    return c


@bp.get("/revisar")
@requiere("certificados.revisar")
def lista():
    rows = get_db().execute(
        """SELECT c.*, u.nombre, u.telefono FROM certificados c JOIN usuarios u ON u.id = c.usuario_id
           WHERE c.estado='pendiente' AND c.usuario_id <> %s ORDER BY c.id""", (current_user.id,)
    ).fetchall()
    return render_template("revisar_certificados.html", rows=rows)


@bp.get("/<int:id>/foto")
@requiere("certificados.revisar")
def foto(id):
    c = _pendiente(id)
    auditar("ver foto de certificado", "certificado", id)
    get_db().commit()
    r = fotos.mostrar(c["foto"])
    r.headers["Cache-Control"] = "no-store"
    return r


@bp.post("/<int:id>")
@requiere("certificados.revisar")
def resolver(id):
    db = get_db()
    c = _pendiente(id)
    decision = request.form.get("decision")
    if decision not in ("aprobar", "rechazar"):
        abort(400)
    try:
        motivo = form_value("motivo")[:300] if decision == "rechazar" else ""
    except ValueError as e:
        flash(str(e), "bad")
        return redirect(url_for("certificados.lista"))
    estado = "aprobado" if decision == "aprobar" else "descartado"
    db.execute("UPDATE certificados SET estado=%s, revisado_por=%s, revisado_en=now() WHERE id=%s", (estado, current_user.id, id))
    auditar(f"{decision} certificado", "certificado", id, despues={"tipo": c["tipo"], "motivo": motivo})
    avisar(
        f"Tu certificado de {c['tipo'].lower()} fue aprobado." if decision == "aprobar"
        else f"No pudimos aprobar tu certificado de {c['tipo'].lower()}. Motivo: {motivo}",
        url_for("certificados.mios"), [c["usuario_id"]],
    )
    db.commit()
    limpiar()
    flash("Certificado aprobado." if decision == "aprobar" else "Certificado rechazado.", "ok")
    return redirect(url_for("certificados.lista"))
