from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from . import fotos, movimientos
from .db import auditar, get_db
from .permisos import requiere
from .util import CATEGORIAS, CON_VENCIMIENTO, UNIDADES, buscado, fecha, form_value, hoy, numero, opcion

bp = Blueprint("inventario", __name__, url_prefix="/donaciones")
CLASES = ["consumible", "equipo"]  # lo que se entrega y lo que se presta


@bp.get("")
@requiere("inventario.ver")
def donaciones():
    q = buscado()
    rows = get_db().execute(
        """SELECT *, NOT (cantidad > 0 AND (fecha_vencimiento IS NULL OR fecha_vencimiento >= %s)) AS no_sirve
           FROM donaciones WHERE activo AND (producto ILIKE %s OR donante ILIKE %s OR categoria ILIKE %s)
           ORDER BY no_sirve, fecha_vencimiento, producto, id""",
        (hoy(),) + (f"%{q}%",) * 3,
    ).fetchall()
    return render_template("donaciones.html", rows=rows, q=q)


@bp.get("/<int:id>")
@requiere("inventario.ver")
def producto(id):
    """Ficha del producto con todo su historial."""
    db = get_db()
    lote = db.execute("SELECT * FROM donaciones WHERE id=%s", (id,)).fetchone()
    if lote is None:
        abort(404)
    rows = db.execute(movimientos.CONSULTA + " WHERE m.donacion_id=%s ORDER BY m.id DESC", (id,)).fetchall()
    return render_template("producto.html", lote=lote, rows=rows)


def _datos():
    """Lo que describe al producto. La cantidad no está aquí: solo cambia con movimientos."""
    data = {
        "producto": form_value("producto"),
        "categoria": form_value("categoria", opcion(CATEGORIAS)),
        "donante": request.form.get("donante", "").replace("\x00", "").strip()[:100] or "Anónimo",
        "fecha_recepcion": form_value("fecha_recepcion", fecha) if request.form.get("fecha_recepcion") else hoy(),
        "fecha_vencimiento": form_value("fecha_vencimiento", fecha) if request.form.get("fecha_vencimiento", "").strip() else None,
    }
    if data["fecha_recepcion"] > hoy():
        raise ValueError("La fecha de recepción no puede ser futura.")
    if data["categoria"] in CON_VENCIMIENTO and data["fecha_vencimiento"] is None:
        raise ValueError(f"La fecha de vencimiento es obligatoria en «{data['categoria']}».")
    return data


@bp.route("/nueva", methods=["GET", "POST"])
@requiere("movimientos.registrar")
def recepcion():
    db = get_db()
    if request.method == "POST":
        try:
            data = _datos() | {"tipo": form_value("tipo", opcion(CLASES)) if request.form.get("tipo") else "consumible", "unidad": form_value("unidad", opcion(UNIDADES))}
            cantidad = form_value("cantidad", numero)
            imagenes = fotos.leer_fotos()
            if not imagenes:
                raise ValueError("Sube al menos una foto de lo que se recibió.")
            rutas = fotos.guardar(imagenes)
            id = db.execute(
                """INSERT INTO donaciones (producto,categoria,cantidad,unidad,donante,fecha_recepcion,fecha_vencimiento,tipo,registrado_por)
                   VALUES (%(producto)s,%(categoria)s,0,%(unidad)s,%(donante)s,%(fecha_recepcion)s,%(fecha_vencimiento)s,%(tipo)s,%(usuario)s)
                   RETURNING id""",
                data | {"usuario": current_user.id},
            ).fetchone()["id"]
            auditar("crear", "donación", id, despues=data)
            mov = movimientos.registrar("recepcion", id, cantidad, 1, fecha=data["fecha_recepcion"])
            movimientos.guardar_evidencias(mov, rutas)
            db.commit()
            flash("Recepción registrada. Sumará al inventario cuando otra persona la apruebe.", "ok")
            return redirect(url_for("movimientos.detalle", id=mov))
        except ValueError as e:
            db.rollback()
            flash(str(e), "bad")
    conocidos = db.execute(
        "SELECT DISTINCT ON (lower(producto)) producto,categoria,unidad,tipo FROM donaciones WHERE activo ORDER BY lower(producto), id DESC"
    ).fetchall()
    return render_template(
        "recepcion.html", row=request.form, categorias=CATEGORIAS, vencen=CON_VENCIMIENTO, unidades=UNIDADES, productos=conocidos, hoy=hoy(),
    )


@bp.route("/<int:id>/editar", methods=["GET", "POST"])
@requiere("inventario.ajustar")
def editar(id):
    db = get_db()
    row = db.execute("SELECT * FROM donaciones WHERE id=%s FOR UPDATE", (id,)).fetchone()
    if row is None:
        abort(404)
    if request.method == "POST":
        try:
            data = _datos()
            db.execute(
                """UPDATE donaciones SET producto=%(producto)s,categoria=%(categoria)s,donante=%(donante)s,
                   fecha_recepcion=%(fecha_recepcion)s,fecha_vencimiento=%(fecha_vencimiento)s WHERE id=%(id)s""",
                data | {"id": id},
            )
            auditar("editar", "donación", id, row, data)
            db.commit()
            flash("Datos actualizados.", "ok")
            return redirect(url_for("inventario.producto", id=id))
        except ValueError as e:
            flash(str(e), "bad")
            row = request.form
    return render_template("donacion_form.html", row=row, id=id, categorias=CATEGORIAS, hoy=hoy())
