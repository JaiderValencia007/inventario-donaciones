"""ZonaCero · Inventario de donaciones (CRUD con Flask + SQLite)."""
import os
import sqlite3
from datetime import date, timedelta

from flask import Flask, abort, flash, g, redirect, render_template, request, url_for

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DATABASE_PATH", os.path.join(BASE_DIR, "instance", "zonacero.db"))

CATEGORIAS = ["Granos y abarrotes", "Frutas y verduras", "Lácteos y refrigerados", "Panadería", "Aseo"]
UNIDADES = ["kg", "L", "und"]
SECTORES = ["Pampalinda", "Cuarto de Legua", "El Refugio", "Santa Isabel", "Nápoles"]
PRIORIDADES = ["Niños menores de 5 años", "Adulto mayor", "Persona con discapacidad", "Madre gestante", "Ninguna"]
DIAS_ENTREGA_RECIENTE = 15

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-zonacero")


# ---------------------------------------------------------------- base de datos
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(seed=False):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    with open(os.path.join(BASE_DIR, "schema.sql"), encoding="utf-8") as f:
        con.executescript(f.read())
    if seed and con.execute("SELECT COUNT(*) FROM donaciones").fetchone()[0] == 0:
        d = lambda n: (date.today() + timedelta(days=n)).isoformat()
        con.executemany(
            "INSERT INTO familias VALUES (?,?,?,?,?)",
            [
                ("1144203571", "Pampalinda", 5, "Niños menores de 5 años", "Lácteos y refrigerados"),
                ("31982465", "Cuarto de Legua", 3, "Adulto mayor", "Granos y abarrotes"),
                ("1107845120", "Pampalinda", 6, "Niños menores de 5 años", "Frutas y verduras"),
                ("66874103", "El Refugio", 2, "Persona con discapacidad", "Granos y abarrotes"),
            ],
        )
        con.executemany(
            "INSERT INTO donaciones (producto,categoria,cantidad,unidad,donante,fecha_recepcion,fecha_vencimiento) VALUES (?,?,?,?,?,?,?)",
            [
                ("Arroz", "Granos y abarrotes", 55, "kg", "Tienda Don Julio", d(-6), d(120)),
                ("Fríjol", "Granos y abarrotes", 24, "kg", "Supermercado El Vecino", d(-5), d(200)),
                ("Leche", "Lácteos y refrigerados", 24, "L", "Tienda Don Julio", d(-2), d(3)),
                ("Pan tajado", "Panadería", 20, "und", "Panadería La Espiga", d(-1), d(2)),
                ("Plátano", "Frutas y verduras", 40, "und", "Fruver Los Andes", d(-2), d(6)),
                ("Tomate", "Frutas y verduras", 12, "kg", "Fruver Los Andes", d(-7), d(-1)),
            ],
        )
        con.executemany(
            "INSERT INTO entregas (familia_doc,donacion_id,cantidad,fecha,responsable) VALUES (?,?,?,?,?)",
            [
                ("31982465", 1, 5, d(-4), "Jorge B."),
                ("1144203571", 3, 6, d(-3), "Ángela P."),
            ],
        )
    con.commit()
    con.close()


def estado_vencimiento(fecha_vencimiento):
    dias = (date.fromisoformat(fecha_vencimiento) - date.today()).days
    if dias < 0:
        return "Vencido", "bad"
    if dias <= 3:
        return f"Vence en {dias} día{'s' if dias != 1 else ''}", "warn"
    return "Vigente", "ok"


def val(row, name, default=""):
    """Valor de un campo, tanto si row es un registro de la BD como un formulario enviado."""
    if row is None or name not in row.keys():
        return default
    v = row[name]
    return f"{v:g}" if isinstance(v, float) else v


app.jinja_env.globals.update(estado_vencimiento=estado_vencimiento, val=val)


def form_value(name, cast=str):
    value = request.form.get(name, "").strip()
    if not value:
        raise ValueError(f"El campo «{name.replace('_', ' ')}» es obligatorio.")
    try:
        return cast(value)
    except ValueError:
        raise ValueError(f"El campo «{name.replace('_', ' ')}» no es válido.")


@app.route("/")
def index():
    return redirect(url_for("donaciones"))


# ---------------------------------------------------------------- donaciones
@app.route("/donaciones")
def donaciones():
    q = request.args.get("q", "").strip()
    rows = get_db().execute(
        "SELECT * FROM donaciones WHERE producto LIKE ? OR donante LIKE ? OR categoria LIKE ? ORDER BY fecha_vencimiento",
        (f"%{q}%",) * 3,
    ).fetchall()
    return render_template("donaciones.html", rows=rows, q=q)


@app.route("/donaciones/nueva", methods=["GET", "POST"])
@app.route("/donaciones/<int:id>/editar", methods=["GET", "POST"])
def donacion_form(id=None):
    db = get_db()
    row = db.execute("SELECT * FROM donaciones WHERE id=?", (id,)).fetchone() if id else None
    if id and row is None:
        abort(404)
    if request.method == "POST":
        try:
            data = (
                form_value("producto"),
                form_value("categoria"),
                form_value("cantidad", float),
                form_value("unidad"),
                form_value("donante"),
                form_value("fecha_recepcion"),
                form_value("fecha_vencimiento"),
            )
            if data[2] < 0:
                raise ValueError("La cantidad no puede ser negativa.")
            if id:
                db.execute(
                    "UPDATE donaciones SET producto=?,categoria=?,cantidad=?,unidad=?,donante=?,fecha_recepcion=?,fecha_vencimiento=? WHERE id=?",
                    data + (id,),
                )
                flash("Donación actualizada.", "ok")
            else:
                db.execute(
                    "INSERT INTO donaciones (producto,categoria,cantidad,unidad,donante,fecha_recepcion,fecha_vencimiento) VALUES (?,?,?,?,?,?,?)",
                    data,
                )
                flash("Donación registrada.", "ok")
            db.commit()
            return redirect(url_for("donaciones"))
        except ValueError as e:
            flash(str(e), "bad")
            row = request.form
    return render_template("donacion_form.html", row=row, id=id, categorias=CATEGORIAS, unidades=UNIDADES, hoy=date.today().isoformat())


@app.post("/donaciones/<int:id>/eliminar")
def donacion_eliminar(id):
    db = get_db()
    try:
        db.execute("DELETE FROM donaciones WHERE id=?", (id,))
        db.commit()
        flash("Donación eliminada.", "ok")
    except sqlite3.IntegrityError:
        flash("No se puede eliminar: esta donación tiene entregas registradas.", "bad")
    return redirect(url_for("donaciones"))


# ---------------------------------------------------------------- familias
@app.route("/familias")
def familias():
    q = request.args.get("q", "").strip()
    rows = get_db().execute(
        """SELECT f.*, MAX(e.fecha) AS ultima_entrega FROM familias f
           LEFT JOIN entregas e ON e.familia_doc = f.documento
           WHERE f.documento LIKE ? OR f.sector LIKE ?
           GROUP BY f.documento ORDER BY f.sector, f.documento""",
        (f"%{q}%",) * 2,
    ).fetchall()
    return render_template("familias.html", rows=rows, q=q)


@app.route("/familias/nueva", methods=["GET", "POST"])
@app.route("/familias/<doc>/editar", methods=["GET", "POST"])
def familia_form(doc=None):
    db = get_db()
    row = db.execute("SELECT * FROM familias WHERE documento=?", (doc,)).fetchone() if doc else None
    if doc and row is None:
        abort(404)
    if request.method == "POST":
        try:
            documento = form_value("documento")
            if not documento.isdigit() or not 6 <= len(documento) <= 11:
                raise ValueError("El documento debe tener entre 6 y 11 dígitos.")
            data = (documento, form_value("sector"), form_value("integrantes", int), form_value("prioridad"), form_value("necesidad"))
            if data[2] < 1:
                raise ValueError("La familia debe tener al menos 1 integrante.")
            if doc:
                db.execute("UPDATE familias SET documento=?,sector=?,integrantes=?,prioridad=?,necesidad=? WHERE documento=?", data + (doc,))
                flash("Familia actualizada.", "ok")
            else:
                db.execute("INSERT INTO familias VALUES (?,?,?,?,?)", data)
                flash("Familia registrada.", "ok")
            db.commit()
            return redirect(url_for("familias"))
        except sqlite3.IntegrityError:
            flash("Ya existe una familia con ese documento. No se creó un registro duplicado.", "bad")
            row = request.form
        except ValueError as e:
            flash(str(e), "bad")
            row = request.form
    return render_template("familia_form.html", row=row, doc=doc, sectores=SECTORES, prioridades=PRIORIDADES, categorias=CATEGORIAS)


@app.post("/familias/<doc>/eliminar")
def familia_eliminar(doc):
    db = get_db()
    try:
        db.execute("DELETE FROM familias WHERE documento=?", (doc,))
        db.commit()
        flash("Familia eliminada.", "ok")
    except sqlite3.IntegrityError:
        flash("No se puede eliminar: esta familia tiene entregas registradas.", "bad")
    return redirect(url_for("familias"))


# ---------------------------------------------------------------- entregas
@app.route("/entregas")
def entregas():
    q = request.args.get("q", "").strip()
    rows = get_db().execute(
        """SELECT e.*, d.producto, d.unidad, f.sector FROM entregas e
           JOIN donaciones d ON d.id = e.donacion_id
           JOIN familias f ON f.documento = e.familia_doc
           WHERE e.familia_doc LIKE ? OR d.producto LIKE ? OR e.responsable LIKE ?
           ORDER BY e.fecha DESC, e.id DESC""",
        (f"%{q}%",) * 3,
    ).fetchall()
    return render_template("entregas.html", rows=rows, q=q)


@app.route("/entregas/nueva", methods=["GET", "POST"])
@app.route("/entregas/<int:id>/editar", methods=["GET", "POST"])
def entrega_form(id=None):
    db = get_db()
    row = db.execute("SELECT * FROM entregas WHERE id=?", (id,)).fetchone() if id else None
    if id and row is None:
        abort(404)
    if request.method == "POST":
        try:
            familia_doc = form_value("familia_doc")
            donacion_id = form_value("donacion_id", int)
            cantidad = form_value("cantidad", float)
            fecha = form_value("fecha")
            responsable = form_value("responsable")
            if cantidad <= 0:
                raise ValueError("La cantidad debe ser mayor que cero.")
            don = db.execute("SELECT * FROM donaciones WHERE id=?", (donacion_id,)).fetchone()
            if don is None:
                raise ValueError("La donación seleccionada no existe.")
            # Si se edita, primero se devuelve al inventario lo entregado antes.
            disponible = don["cantidad"]
            if row and row["donacion_id"] == donacion_id:
                disponible += row["cantidad"]
            if cantidad > disponible:
                raise ValueError(f"Solo hay {disponible:g} {don['unidad']} de {don['producto']} disponibles.")
            reciente = db.execute(
                "SELECT MAX(fecha) FROM entregas WHERE familia_doc=? AND fecha >= ? AND id != ?",
                (familia_doc, (date.fromisoformat(fecha) - timedelta(days=DIAS_ENTREGA_RECIENTE)).isoformat(), id or 0),
            ).fetchone()[0]
            if row:
                db.execute("UPDATE donaciones SET cantidad = cantidad + ? WHERE id=?", (row["cantidad"], row["donacion_id"]))
                db.execute(
                    "UPDATE entregas SET familia_doc=?,donacion_id=?,cantidad=?,fecha=?,responsable=? WHERE id=?",
                    (familia_doc, donacion_id, cantidad, fecha, responsable, id),
                )
            else:
                db.execute(
                    "INSERT INTO entregas (familia_doc,donacion_id,cantidad,fecha,responsable) VALUES (?,?,?,?,?)",
                    (familia_doc, donacion_id, cantidad, fecha, responsable),
                )
            db.execute("UPDATE donaciones SET cantidad = cantidad - ? WHERE id=?", (cantidad, donacion_id))
            db.commit()
            flash("Entrega guardada y descontada del inventario.", "ok")
            if reciente:
                flash(f"Atención: la familia {familia_doc} ya había recibido una entrega el {reciente}.", "warn")
            return redirect(url_for("entregas"))
        except ValueError as e:
            db.rollback()
            flash(str(e), "bad")
            row = request.form
    familias_rows = db.execute("SELECT documento, sector, integrantes FROM familias ORDER BY documento").fetchall()
    donaciones_rows = db.execute(
        "SELECT * FROM donaciones WHERE (cantidad > 0 AND fecha_vencimiento >= ?) OR id = ? ORDER BY fecha_vencimiento",
        (date.today().isoformat(), row["donacion_id"] if row and "donacion_id" in row.keys() else 0),
    ).fetchall()
    return render_template("entrega_form.html", row=row, id=id, familias=familias_rows, donaciones=donaciones_rows, hoy=date.today().isoformat())


@app.post("/entregas/<int:id>/eliminar")
def entrega_eliminar(id):
    db = get_db()
    row = db.execute("SELECT * FROM entregas WHERE id=?", (id,)).fetchone()
    if row:
        db.execute("UPDATE donaciones SET cantidad = cantidad + ? WHERE id=?", (row["cantidad"], row["donacion_id"]))
        db.execute("DELETE FROM entregas WHERE id=?", (id,))
        db.commit()
        flash("Entrega eliminada. La cantidad volvió al inventario.", "ok")
    return redirect(url_for("entregas"))


init_db(seed=os.environ.get("SEED_DEMO", "1") == "1")

if __name__ == "__main__":
    app.run(debug=True)
