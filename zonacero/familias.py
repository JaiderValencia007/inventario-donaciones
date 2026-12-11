import psycopg
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import auditar, get_db
from .permisos import requiere
from .util import CATEGORIAS, PRIORIDADES, SECTORES, buscado, entero, form_value, opcion

bp = Blueprint("familias", __name__, url_prefix="/familias")


# La búsqueda va por POST para que los documentos no queden en las URL ni en los registros del servidor.
@bp.route("", methods=["GET", "POST"])
@requiere("familias.ver")
def lista():
    q = buscado()
    rows = get_db().execute(
        """SELECT f.*, MAX(e.fecha) AS ultima_entrega FROM familias f
           LEFT JOIN movimientos e ON e.familia_id = f.id AND e.tipo = 'entrega' AND e.estado = 'aprobado'
           WHERE f.documento ILIKE %s OR f.sector ILIKE %s
           GROUP BY f.id ORDER BY f.sector, f.documento""",
        (f"%{q}%",) * 2,
    ).fetchall()
    return render_template("familias.html", rows=rows, q=q)


@bp.route("/nueva", methods=["GET", "POST"])
@bp.route("/<int:id>/editar", methods=["GET", "POST"])
@requiere("familias.editar")
def familia_form(id=None):
    db = get_db()
    row = db.execute("SELECT * FROM familias WHERE id=%s FOR UPDATE", (id,)).fetchone() if id else None
    if id and row is None:
        abort(404)
    if request.method == "POST":
        try:
            data = {
                "documento": form_value("documento"),
                "sector": form_value("sector", opcion(SECTORES)),
                "integrantes": form_value("integrantes", entero),
                "prioridad": form_value("prioridad", opcion(PRIORIDADES)),
                "necesidad": form_value("necesidad", opcion(CATEGORIAS)),
            }
            if not request.form.get("autorizo"):
                raise ValueError("Falta la autorización de la familia para guardar sus datos.")
            doc = data["documento"]
            if not (doc.isascii() and doc.isdigit() and 6 <= len(doc) <= 11):
                raise ValueError("El documento debe tener entre 6 y 11 dígitos.")
            if data["integrantes"] < 1:
                raise ValueError("La familia debe tener al menos 1 integrante.")
            if id:
                db.execute(
                    """UPDATE familias SET documento=%(documento)s,sector=%(sector)s,integrantes=%(integrantes)s,
                       prioridad=%(prioridad)s,necesidad=%(necesidad)s,autorizacion_en=COALESCE(autorizacion_en,now()) WHERE id=%(id)s""",
                    data | {"id": id},
                )
                auditar("editar", "familia", id, row, data)
            else:
                nuevo = db.execute(
                    """INSERT INTO familias (documento,sector,integrantes,prioridad,necesidad,autorizacion_en)
                       VALUES (%(documento)s,%(sector)s,%(integrantes)s,%(prioridad)s,%(necesidad)s,now()) RETURNING id""",
                    data,
                ).fetchone()["id"]
                auditar("crear", "familia", nuevo, despues=data)
            db.commit()
            flash("Familia actualizada." if id else "Familia registrada.", "ok")
            return redirect(url_for("familias.lista"))
        except psycopg.errors.UniqueViolation:
            db.rollback()
            flash("Ya existe una familia con ese documento. No se creó un registro duplicado.", "bad")
            row = request.form
        except ValueError as e:
            flash(str(e), "bad")
            row = request.form
    return render_template("familia_form.html", row=row, id=id, sectores=SECTORES, prioridades=PRIORIDADES, categorias=CATEGORIAS)


@bp.post("/<int:id>/eliminar")
@requiere("familias.editar")
def familia_eliminar(id):
    db = get_db()
    try:
        row = db.execute("DELETE FROM familias WHERE id=%s RETURNING *", (id,)).fetchone()
        if row:
            auditar("eliminar", "familia", id, antes=row)
            flash("Familia eliminada.", "ok")
        db.commit()
    except psycopg.errors.ForeignKeyViolation:
        db.rollback()
        flash("No se puede eliminar: esta familia tiene entregas registradas.", "bad")
    return redirect(url_for("familias.lista"))
