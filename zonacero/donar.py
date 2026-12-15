"""Página pública «Qué donar hoy»: qué hace falta, qué no llevar y dónde entregarlo."""
from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from . import emergencias, panel
from .db import auditar, get_db
from .permisos import publico, requiere
from .util import BOGOTA, form_value, opcion

bp = Blueprint("donar", __name__, url_prefix="/donar")

NIVELES = {"urgente": "Urgente", "sirve": "También sirve", "suficiente": "Ya hay suficiente"}
NO_LLEVAR = "Ropa sucia o rota\nComida preparada, abierta o vencida\nMedicamentos abiertos o vencidos"
DIAS_VIEJA = 3


def leer_punto():
    return get_db().execute("SELECT * FROM punto_donacion").fetchone()


def leer_lista():
    return get_db().execute("SELECT * FROM se_necesita ORDER BY lower(producto)").fetchall()


def _refrescar():
    get_db().execute("UPDATE punto_donacion SET actualizado_en=now(), actualizado_por=%s", (current_user.id,))


@bp.get("")
@publico
def ver():
    punto, filas = leer_punto(), leer_lista()
    lista = {n: [f for f in filas if f["nivel"] == n] for n in NIVELES}
    vieja = punto and datetime.now(BOGOTA) - punto["actualizado_en"] > timedelta(days=DIAS_VIEJA)
    return render_template("donar.html", punto=punto, lista=lista, vieja=vieja)


def _sugerencias(ya):
    """Lo que se acaba en bodega o piden en emergencias. Solo son ideas: una persona decide qué se publica."""
    pedidos = get_db().execute(
        f"""SELECT DISTINCT x.nombre FROM ({emergencias.NECESIDADES}) x JOIN emergencias e ON e.id = x.emergencia_id
            WHERE e.estado = ANY(%s) AND x.activa AND x.clase='insumo' AND x.falta > 0 ORDER BY 1 LIMIT 20""", (emergencias.ABIERTAS,)
    ).fetchall()
    vistos, ideas = {f["producto"].lower() for f in ya}, []
    for nombre in [p["nombre"] for p in pedidos] + [p["producto"] for p in panel.stock_bajo()]:
        if nombre.lower() not in vistos:
            vistos.add(nombre.lower())
            ideas.append(nombre)
    return ideas


@bp.route("/editar", methods=["GET", "POST"])
@requiere("donar.editar")
def editar():
    db = get_db()
    punto = leer_punto()
    if request.method == "POST":
        try:
            datos = {c: request.form.get(c, "").replace("\x00", "").strip()[:largo]
                     for c, largo in (("lugar", 200), ("horario", 200), ("telefono", 30), ("no_llevar", 1000))}
            datos["recibiendo"] = request.form.get("recibiendo") == "1"
            if datos["recibiendo"] and not (datos["lugar"] and datos["horario"]):
                raise ValueError("Para recibir donaciones, escribe la dirección y el horario.")
            db.execute(
                """INSERT INTO punto_donacion (recibiendo,lugar,horario,telefono,no_llevar,actualizado_por)
                   VALUES (%(recibiendo)s,%(lugar)s,%(horario)s,%(telefono)s,%(no_llevar)s,%(yo)s)
                   ON CONFLICT (id) DO UPDATE SET recibiendo=EXCLUDED.recibiendo, lugar=EXCLUDED.lugar, horario=EXCLUDED.horario,
                     telefono=EXCLUDED.telefono, no_llevar=EXCLUDED.no_llevar, actualizado_por=EXCLUDED.actualizado_por, actualizado_en=now()""",
                datos | {"yo": current_user.id},
            )
            auditar("editar punto de donación", "página pública", 1, punto, datos)
            db.commit()
            flash("Publicado.", "ok")
            return redirect(url_for("donar.editar"))
        except ValueError as e:
            flash(str(e), "bad")
            punto = request.form
    lista = leer_lista()
    return render_template(
        "donar_editar.html", punto=punto, lista=lista, niveles=NIVELES, ideas=_sugerencias(lista), no_llevar=NO_LLEVAR,
    )


@bp.post("/confirmar")
@requiere("donar.editar")
def confirmar():
    _refrescar()
    auditar("confirmar que la lista sigue igual", "página pública", 1)
    get_db().commit()
    flash("Listo: la página dice que se actualizó ahora.", "ok")
    return redirect(url_for("donar.editar"))


@bp.post("/lista")
@requiere("donar.editar")
def agregar():
    try:
        producto, nivel = form_value("producto")[:80], form_value("nivel", opcion(NIVELES))
        get_db().execute(
            """INSERT INTO se_necesita (producto,nivel,agregado_por) VALUES (%s,%s,%s)
               ON CONFLICT (lower(producto)) DO UPDATE SET nivel=EXCLUDED.nivel""", (producto, nivel, current_user.id)
        )
        _refrescar()
        auditar("publicar en «Qué donar»", "página pública", 1, despues={"producto": producto, "nivel": nivel})
        get_db().commit()
        flash(f"«{producto}» quedó en la lista.", "ok")
    except ValueError as e:
        flash(str(e), "bad")
    return redirect(url_for("donar.editar"))


@bp.post("/lista/<int:id>")
@requiere("donar.editar")
def cambiar(id):
    db = get_db()
    nivel = request.form.get("nivel")
    if nivel == "quitar":
        fila = db.execute("DELETE FROM se_necesita WHERE id=%s RETURNING producto", (id,)).fetchone()
    elif nivel in NIVELES:
        fila = db.execute("UPDATE se_necesita SET nivel=%s WHERE id=%s RETURNING producto", (nivel, id)).fetchone()
    else:
        abort(400)
    if fila:
        _refrescar()
        auditar("cambiar «Qué donar»", "página pública", 1, despues={"producto": fila["producto"], "nivel": nivel})
        db.commit()
        flash(f"«{fila['producto']}»: {'quitado' if nivel == 'quitar' else NIVELES[nivel].lower()}.", "ok")
    return redirect(url_for("donar.editar"))
