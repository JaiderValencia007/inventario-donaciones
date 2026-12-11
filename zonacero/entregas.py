from datetime import timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from .db import auditar, get_db
from .permisos import requiere
from .util import buscado, entero, fecha as a_fecha, form_value, hoy, num, numero

bp = Blueprint("entregas", __name__, url_prefix="/entregas")
DIAS_ENTREGA_RECIENTE = 15


@bp.route("", methods=["GET", "POST"])  # POST: búsqueda por documento, fuera de la URL
@requiere("entregas.ver")
def lista():
    q = buscado()
    rows = get_db().execute(
        """SELECT e.*, d.producto, d.unidad, f.sector, f.documento FROM entregas e
           JOIN donaciones d ON d.id = e.donacion_id
           JOIN familias f ON f.id = e.familia_id
           WHERE f.documento ILIKE %s OR d.producto ILIKE %s OR e.responsable ILIKE %s
           ORDER BY e.fecha DESC, e.id DESC""",
        (f"%{q}%",) * 3,
    ).fetchall()
    return render_template("entregas.html", rows=rows, q=q)


def _guardar(db, previa):
    """Valida el formulario y guarda la entrega. Devuelve (familia, fecha de entrega reciente o None)."""
    data = {
        "familia_id": form_value("familia_id", entero),
        "donacion_id": form_value("donacion_id", entero),
        "cantidad": form_value("cantidad", numero),
        "fecha": form_value("fecha", a_fecha),
        "responsable": form_value("responsable"),
    }
    if data["cantidad"] <= 0:
        raise ValueError("La cantidad debe ser mayor que cero.")
    if not hoy() - timedelta(days=3650) <= data["fecha"] <= hoy():
        raise ValueError("La fecha de la entrega no puede ser futura.")
    familia = db.execute("SELECT * FROM familias WHERE id=%s", (data["familia_id"],)).fetchone()
    if familia is None:
        raise ValueError("La familia seleccionada no existe.")
    # Se bloquean en orden los lotes implicados: dos entregas a la vez no pueden gastar lo mismo.
    ids = [data["donacion_id"]] + ([previa["donacion_id"]] if previa else [])
    lotes = db.execute("SELECT * FROM donaciones WHERE id = ANY(%s) ORDER BY id FOR UPDATE", (ids,)).fetchall()
    lote = next((d for d in lotes if d["id"] == data["donacion_id"]), None)
    if lote is None:
        raise ValueError("La donación seleccionada no existe.")
    mismo_lote = previa is not None and previa["donacion_id"] == lote["id"]
    if lote["fecha_vencimiento"] < hoy() and not mismo_lote:
        raise ValueError(f"{lote['producto']} está vencido y no se puede entregar.")
    # Si se edita, lo entregado antes vuelve a estar disponible.
    disponible = lote["cantidad"] + (previa["cantidad"] if mismo_lote else 0)
    if data["cantidad"] > disponible:
        raise ValueError(f"Solo hay {num(disponible)} {lote['unidad']} de {lote['producto']} disponibles.")
    reciente = db.execute(
        "SELECT MAX(fecha) AS f FROM entregas WHERE familia_id=%s AND fecha >= %s AND id <> %s",
        (familia["id"], data["fecha"] - timedelta(days=DIAS_ENTREGA_RECIENTE), previa["id"] if previa else 0),
    ).fetchone()["f"]
    if previa:
        db.execute("UPDATE donaciones SET cantidad = cantidad + %s WHERE id=%s", (previa["cantidad"], previa["donacion_id"]))
        db.execute(
            """UPDATE entregas SET familia_id=%(familia_id)s,donacion_id=%(donacion_id)s,cantidad=%(cantidad)s,
               fecha=%(fecha)s,responsable=%(responsable)s WHERE id=%(id)s""",
            data | {"id": previa["id"]},
        )
        auditar("editar", "entrega", previa["id"], previa, data)
    else:
        nuevo = db.execute(
            """INSERT INTO entregas (familia_id,donacion_id,cantidad,fecha,responsable,registrado_por)
               VALUES (%(familia_id)s,%(donacion_id)s,%(cantidad)s,%(fecha)s,%(responsable)s,%(usuario)s) RETURNING id""",
            data | {"usuario": current_user.id},
        ).fetchone()["id"]
        auditar("crear", "entrega", nuevo, despues=data)
    db.execute("UPDATE donaciones SET cantidad = cantidad - %s WHERE id=%s", (data["cantidad"], lote["id"]))
    return familia, reciente


@bp.route("/nueva", methods=["GET", "POST"])
@bp.route("/<int:id>/editar", methods=["GET", "POST"])
@requiere("entregas.editar")
def entrega_form(id=None):
    db = get_db()
    previa = db.execute("SELECT * FROM entregas WHERE id=%s FOR UPDATE", (id,)).fetchone() if id else None
    if id and previa is None:
        abort(404)
    row = previa
    if request.method == "POST":
        try:
            familia, reciente = _guardar(db, previa)
            db.commit()
            flash("Entrega guardada y descontada del inventario.", "ok")
            if reciente:
                flash(f"Atención: la familia {familia['documento']} ya había recibido una entrega el {reciente}.", "warn")
            return redirect(url_for("entregas.lista"))
        except ValueError as e:
            db.rollback()
            flash(str(e), "bad")
            row = request.form
    familias = db.execute("SELECT id, documento, sector, integrantes FROM familias ORDER BY documento").fetchall()
    donaciones = db.execute(
        "SELECT * FROM donaciones WHERE (cantidad > 0 AND fecha_vencimiento >= %s) OR id = %s ORDER BY fecha_vencimiento",
        (hoy(), previa["donacion_id"] if previa else 0),
    ).fetchall()
    return render_template("entrega_form.html", row=row, id=id, familias=familias, donaciones=donaciones, hoy=hoy())


@bp.post("/<int:id>/eliminar")
@requiere("entregas.editar")
def entrega_eliminar(id):
    db = get_db()
    row = db.execute("DELETE FROM entregas WHERE id=%s RETURNING *", (id,)).fetchone()
    if row:
        db.execute("UPDATE donaciones SET cantidad = cantidad + %s WHERE id=%s", (row["cantidad"], row["donacion_id"]))
        auditar("eliminar", "entrega", id, antes=row)
        db.commit()
        flash("Entrega eliminada. La cantidad volvió al inventario.", "ok")
    return redirect(url_for("entregas.lista"))
