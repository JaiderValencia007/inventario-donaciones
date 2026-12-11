import psycopg
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from .db import auditar, get_db
from .permisos import requiere
from .util import CATEGORIAS, UNIDADES, buscado, fecha, form_value, hoy, numero, opcion

bp = Blueprint("inventario", __name__, url_prefix="/donaciones")


@bp.get("")
@requiere("inventario.ver")
def donaciones():
    q = buscado()
    rows = get_db().execute(
        "SELECT * FROM donaciones WHERE producto ILIKE %s OR donante ILIKE %s OR categoria ILIKE %s ORDER BY fecha_vencimiento, id",
        (f"%{q}%",) * 3,
    ).fetchall()
    return render_template("donaciones.html", rows=rows, q=q)


@bp.route("/nueva", methods=["GET", "POST"])
@bp.route("/<int:id>/editar", methods=["GET", "POST"])
@requiere("inventario.editar")
def donacion_form(id=None):
    db = get_db()
    row = db.execute("SELECT * FROM donaciones WHERE id=%s FOR UPDATE", (id,)).fetchone() if id else None
    if id and row is None:
        abort(404)
    if request.method == "POST":
        try:
            data = {
                "producto": form_value("producto"),
                "categoria": form_value("categoria", opcion(CATEGORIAS)),
                "cantidad": form_value("cantidad", numero),
                "unidad": form_value("unidad", opcion(UNIDADES)),
                "donante": form_value("donante"),
                "fecha_recepcion": form_value("fecha_recepcion", fecha),
                "fecha_vencimiento": form_value("fecha_vencimiento", fecha),
            }
            if data["cantidad"] < 0:
                raise ValueError("La cantidad no puede ser negativa.")
            if id:
                db.execute(
                    """UPDATE donaciones SET producto=%(producto)s,categoria=%(categoria)s,cantidad=%(cantidad)s,unidad=%(unidad)s,
                       donante=%(donante)s,fecha_recepcion=%(fecha_recepcion)s,fecha_vencimiento=%(fecha_vencimiento)s WHERE id=%(id)s""",
                    data | {"id": id},
                )
                auditar("editar", "donación", id, row, data)
                flash("Donación actualizada.", "ok")
            else:
                nuevo = db.execute(
                    """INSERT INTO donaciones (producto,categoria,cantidad,unidad,donante,fecha_recepcion,fecha_vencimiento,registrado_por)
                       VALUES (%(producto)s,%(categoria)s,%(cantidad)s,%(unidad)s,%(donante)s,%(fecha_recepcion)s,%(fecha_vencimiento)s,%(usuario)s)
                       RETURNING id""",
                    data | {"usuario": current_user.id},
                ).fetchone()["id"]
                auditar("crear", "donación", nuevo, despues=data)
                flash("Donación registrada.", "ok")
            db.commit()
            return redirect(url_for("inventario.donaciones"))
        except ValueError as e:
            flash(str(e), "bad")
            row = request.form
    return render_template("donacion_form.html", row=row, id=id, categorias=CATEGORIAS, unidades=UNIDADES, hoy=hoy())


@bp.post("/<int:id>/eliminar")
@requiere("inventario.editar")
def donacion_eliminar(id):
    db = get_db()
    try:
        row = db.execute("DELETE FROM donaciones WHERE id=%s RETURNING *", (id,)).fetchone()
        if row:
            auditar("eliminar", "donación", id, antes=row)
            flash("Donación eliminada.", "ok")
        db.commit()
    except psycopg.errors.ForeignKeyViolation:
        db.rollback()
        flash("No se puede eliminar: esta donación tiene entregas registradas.", "bad")
    return redirect(url_for("inventario.donaciones"))
