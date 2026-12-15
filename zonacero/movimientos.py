"""Movimientos de inventario: registro, evidencias y aprobación. Es el único módulo que cambia existencias."""
from datetime import timedelta

import psycopg
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from . import fotos
from .avisos import avisar
from .db import auditar, get_db
from .permisos import puede, requiere
from .util import buscado, entero, fecha as a_fecha, form_value, hoy, num, numero, opcion

bp = Blueprint("movimientos", __name__, url_prefix="/movimientos")

TIPOS = {
    "recepcion": "Recepción",
    "entrega": "Entrega",
    "ajuste": "Ajuste",
    "prestamo": "Préstamo",
    "devolucion": "Devolución",
    "perdida": "Daño o pérdida",
    "anulacion": "Anulación",
    "despacho": "Despacho a emergencia",
}
ESTADOS = {  # texto, color
    "pendiente": ("Pendiente", "warn"),
    "aprobado": ("Aprobado", "ok"),
    "rechazado": ("Rechazado", "bad"),
    "cancelado": ("Cancelado", "bad"),
    "anulado": ("Anulado", "bad"),
}
EXIGEN_FOTO = {"recepcion", "entrega", "prestamo", "devolucion"}
DIAS_ENTREGA_RECIENTE = 15
LIMITE = 200  # filas por lista

CONSULTA = """
    SELECT m.*, n.emergencia_id, d.producto, d.unidad, f.documento, f.sector, r.nombre AS registro, a.nombre AS reviso,
           (SELECT count(*) FROM evidencias e WHERE e.movimiento_id = m.id) AS fotos,
           CASE WHEN m.tipo = 'prestamo' AND m.estado = 'aprobado' THEN m.cantidad - COALESCE(
               (SELECT sum(h.cantidad) FROM movimientos h WHERE h.refiere_a = m.id
                AND h.tipo IN ('devolucion','perdida') AND h.estado IN ('pendiente','aprobado')), 0) END AS por_devolver
    FROM movimientos m
    JOIN donaciones d ON d.id = m.donacion_id
    LEFT JOIN familias f ON f.id = m.familia_id
    LEFT JOIN usuarios r ON r.id = m.registrado_por
    LEFT JOIN usuarios a ON a.id = m.resuelto_por
    LEFT JOIN compromisos k ON k.movimiento_id = m.id
    LEFT JOIN necesidades n ON n.id = k.necesidad_id
"""


# ---------------------------------------------------------------- reglas de existencias
def registrar(tipo, donacion_id, cantidad, signo, **extra):
    """Registra un movimiento pendiente. Si resta, reserva la cantidad de inmediato. No hace commit."""
    db = get_db()
    lote = db.execute("SELECT * FROM donaciones WHERE id=%s FOR UPDATE", (donacion_id,)).fetchone()
    if lote is None:
        raise ValueError("El producto seleccionado no existe.")
    if cantidad <= 0:
        raise ValueError("La cantidad debe ser mayor que cero.")
    if lote["tipo"] == "equipo" and cantidad != int(cantidad):
        raise ValueError("Los equipos se cuentan por unidades completas.")
    if tipo in ("entrega", "prestamo", "ajuste", "despacho") and not lote["activo"]:
        raise ValueError(f"La recepción de {lote['producto']} todavía no está aprobada.")
    if tipo == "entrega" and lote["tipo"] == "equipo":
        raise ValueError("Los equipos no se entregan: se prestan.")
    if tipo == "prestamo" and lote["tipo"] != "equipo":
        raise ValueError("Solo se prestan equipos.")
    if tipo in ("entrega", "prestamo", "despacho") and lote["fecha_vencimiento"] and lote["fecha_vencimiento"] < hoy():
        raise ValueError(f"{lote['producto']} está vencido y no se puede usar.")
    delta = signo * cantidad
    if delta < 0:
        if cantidad > lote["cantidad"]:
            raise ValueError(f"Solo hay {num(lote['cantidad'])} {lote['unidad']} de {lote['producto']} disponibles.")
        db.execute("UPDATE donaciones SET cantidad = cantidad + %s WHERE id=%s", (delta, donacion_id))
    datos = {"donacion_id": donacion_id, "tipo": tipo, "cantidad": cantidad, "delta": delta, "fecha": hoy(),
             "familia_id": None, "persona": None, "motivo": None, "refiere_a": None} | extra
    id = db.execute(
        """INSERT INTO movimientos (donacion_id,tipo,cantidad,delta,fecha,familia_id,persona,motivo,refiere_a,registrado_por)
           VALUES (%(donacion_id)s,%(tipo)s,%(cantidad)s,%(delta)s,%(fecha)s,%(familia_id)s,%(persona)s,%(motivo)s,%(refiere_a)s,%(usuario)s)
           RETURNING id""",
        datos | {"usuario": current_user.id},
    ).fetchone()["id"]
    auditar("registrar", "movimiento", id, despues=datos)
    return id


def guardar_evidencias(movimiento_id, rutas):
    for ruta in rutas:
        get_db().execute(
            "INSERT INTO evidencias (movimiento_id,ruta,subida_por) VALUES (%s,%s,%s)", (movimiento_id, ruta, current_user.id)
        )


def _resolver(m, estado, motivo=None):
    """Aprueba, rechaza o cancela un movimiento ya bloqueado con FOR UPDATE. No hace commit."""
    db = get_db()
    if m["estado"] != "pendiente":
        raise ValueError("Este registro ya había sido resuelto.")
    if (estado == "cancelado") != (m["registrado_por"] == current_user.id):
        raise ValueError("No puedes aprobar ni rechazar lo que tú registraste.")
    db.execute("SELECT 1 FROM donaciones WHERE id=%s FOR UPDATE", (m["donacion_id"],))
    cambio = 0
    if estado == "aprobado":
        if m["tipo"] in EXIGEN_FOTO and not m["emergencia_id"] and not db.execute("SELECT 1 FROM evidencias WHERE movimiento_id=%s LIMIT 1", (m["id"],)).fetchone():
            raise ValueError("No se puede aprobar sin una foto de evidencia.")
        cambio = max(m["delta"], 0)
        if m["tipo"] == "recepcion":
            db.execute("UPDATE donaciones SET activo=TRUE WHERE id=%s", (m["donacion_id"],))
        elif m["tipo"] == "anulacion":
            original = db.execute(
                "UPDATE movimientos SET estado='anulado' WHERE id=%s AND estado='aprobado' RETURNING tipo", (m["refiere_a"],)
            ).fetchone()
            if original["tipo"] == "recepcion":
                db.execute("UPDATE donaciones SET activo=FALSE WHERE id=%s", (m["donacion_id"],))
    else:
        cambio = max(-m["delta"], 0)  # se libera lo reservado
        db.execute("UPDATE compromisos SET estado='cancelado', actualizado_en=now() WHERE movimiento_id=%s", (m["id"],))
    if cambio:
        db.execute("UPDATE donaciones SET cantidad = cantidad + %s WHERE id=%s", (cambio, m["donacion_id"]))
    db.execute(
        "UPDATE movimientos SET estado=%s, resuelto_por=%s, resuelto_en=now(), motivo_rechazo=%s WHERE id=%s",
        (estado, current_user.id, motivo, m["id"]),
    )
    auditar(estado, "movimiento", m["id"], {"estado": "pendiente"}, {"estado": estado, "motivo": motivo})
    avisar(
        f"{TIPOS[m['tipo']]} de {m['producto']}: {ESTADOS[estado][0].lower()}" + (f". Motivo: {motivo}" if motivo else "."),
        url_for("movimientos.detalle", id=m["id"]), [m["registrado_por"]],
    )
    from . import ofrecidas  # aquí para no crear una importación circular
    ofrecidas.al_resolver(m["id"], estado, motivo)


def confirmar_despacho(id):
    """El líder de la emergencia confirma que llegó lo que bodega despachó. No hace commit."""
    db = get_db()
    db.execute("SELECT 1 FROM movimientos WHERE id=%s FOR UPDATE", (id,))
    m = db.execute(CONSULTA + " WHERE m.id=%s", (id,)).fetchone()
    _resolver(m, "aprobado")


# ---------------------------------------------------------------- consultas
def pendientes():
    """Cuántos movimientos puede revisar el usuario actual (para el menú)."""
    if not puede("movimientos.aprobar"):
        return 0
    return get_db().execute(
        "SELECT count(*) AS n FROM movimientos m WHERE estado='pendiente' AND registrado_por IS DISTINCT FROM %s"
        " AND NOT EXISTS (SELECT 1 FROM compromisos k WHERE k.movimiento_id = m.id)", (current_user.id,)
    ).fetchone()["n"]


def _buscar(id, bloquear=False):
    """El movimiento, si existe y el usuario puede verlo."""
    db = get_db()
    if bloquear and not db.execute("SELECT 1 FROM movimientos WHERE id=%s FOR UPDATE", (id,)).fetchone():
        abort(404)
    m = db.execute(CONSULTA + " WHERE m.id=%s", (id,)).fetchone()
    if m is None:
        abort(404)
    if not puede("movimientos.ver_todos") and m["registrado_por"] != current_user.id:
        abort(403)
    return m


@bp.route("", methods=["GET", "POST"])  # POST: búsqueda por documento, fuera de la URL
@requiere("movimientos.registrar")
def lista():
    q, tipo, estado = buscado(), request.args.get("tipo"), request.args.get("estado")
    tipo, estado = tipo if tipo in TIPOS else None, estado if estado in ESTADOS else None
    rows = get_db().execute(
        CONSULTA + """
        WHERE (d.producto ILIKE %(q)s OR m.persona ILIKE %(q)s OR f.documento ILIKE %(q)s)
          AND (%(tipo)s::text IS NULL OR m.tipo = %(tipo)s) AND (%(estado)s::text IS NULL OR m.estado = %(estado)s)
          AND (%(todos)s OR m.registrado_por = %(yo)s)
        ORDER BY m.estado = 'pendiente' DESC, m.id DESC LIMIT %(limite)s""",
        {"q": f"%{q}%", "tipo": tipo, "estado": estado, "todos": puede("movimientos.ver_todos"), "yo": current_user.id, "limite": LIMITE},
    ).fetchall()
    return render_template("movimientos.html", rows=rows, q=q, tipo=tipo, estado=estado, limite=LIMITE)


@bp.get("/<int:id>")
@requiere("movimientos.registrar")
def detalle(id):
    m = _buscar(id)
    db = get_db()
    evidencias = db.execute(
        "SELECT e.*, u.nombre FROM evidencias e JOIN usuarios u ON u.id = e.subida_por WHERE movimiento_id=%s ORDER BY e.id", (id,)
    ).fetchall()
    relacionados = db.execute(CONSULTA + " WHERE m.refiere_a=%s ORDER BY m.id", (id,)).fetchall()
    return render_template(
        "movimiento.html", m=m, evidencias=evidencias, relacionados=relacionados,
        propio=m["registrado_por"] == current_user.id, exige_foto=m["tipo"] in EXIGEN_FOTO and not m["emergencia_id"], max_fotos=fotos.MAX_FOTOS,
        anulable=m["estado"] == "aprobado" and m["tipo"] != "anulacion" and not any(r["estado"] in ("pendiente", "aprobado") for r in relacionados),
    )


@bp.get("/evidencias/<int:id>")
@requiere("movimientos.registrar")
def evidencia(id):
    e = get_db().execute("SELECT * FROM evidencias WHERE id=%s", (id,)).fetchone()
    if e is None:
        abort(404)
    _buscar(e["movimiento_id"])
    return fotos.mostrar(e["ruta"])


# ---------------------------------------------------------------- acciones sobre un movimiento
def _accion(id, hacer, exito):
    """Bloquea el movimiento, ejecuta hacer(m) y guarda; si una regla lo impide, lo explica."""
    m = _buscar(id, bloquear=True)
    try:
        hacer(m)
        get_db().commit()
        flash(exito, "ok")
    except ValueError as e:
        get_db().rollback()
        flash(str(e), "bad")
    except psycopg.errors.UniqueViolation:
        get_db().rollback()
        flash("Ya hay una anulación en curso.", "bad")
    return redirect(url_for("movimientos.detalle", id=id))


@bp.post("/<int:id>/aprobar")
@requiere("movimientos.aprobar")
def aprobar(id):
    def hacer(m):
        if m["emergencia_id"]:
            raise ValueError("Este despacho lo confirma el líder en la emergencia.")
        _resolver(m, "aprobado")
    return _accion(id, hacer, "Aprobado.")


@bp.post("/<int:id>/rechazar")
@requiere("movimientos.aprobar")
def rechazar(id):
    return _accion(id, lambda m: _resolver(m, "rechazado", form_value("motivo")), "Rechazado.")


@bp.post("/<int:id>/cancelar")
@requiere("movimientos.registrar")
def cancelar(id):
    def hacer(m):
        if m["registrado_por"] != current_user.id:
            raise ValueError("Solo quien lo registró puede cancelarlo.")
        _resolver(m, "cancelado")
    return _accion(id, hacer, "Registro cancelado.")


@bp.post("/<int:id>/evidencias")
@requiere("movimientos.registrar")
def subir_evidencias(id):
    def hacer(m):
        if m["registrado_por"] != current_user.id:
            raise ValueError("Solo quien lo registró puede subir las fotos.")
        if m["estado"] != "pendiente":
            raise ValueError("Este registro ya fue resuelto.")
        imagenes = fotos.leer_fotos()
        if not imagenes:
            raise ValueError("Elige al menos una foto.")
        if m["fotos"] + len(imagenes) > fotos.MAX_FOTOS:
            raise ValueError(f"Cada registro admite máximo {fotos.MAX_FOTOS} fotos.")
        guardar_evidencias(id, fotos.guardar(imagenes))
        auditar("subir evidencia", "movimiento", id, despues={"fotos": len(imagenes)})
    return _accion(id, hacer, "Foto guardada. Falta que otra persona lo apruebe.")


@bp.post("/<int:id>/anular")
@requiere("inventario.ajustar")
def anular(id):
    def hacer(m):
        if m["estado"] != "aprobado" or m["tipo"] == "anulacion":
            raise ValueError("Solo se anulan registros aprobados.")
        if get_db().execute(
            "SELECT 1 FROM movimientos WHERE refiere_a=%s AND estado IN ('pendiente','aprobado') LIMIT 1", (id,)
        ).fetchone():
            raise ValueError("Tiene devoluciones o una anulación en curso. Resuelve eso primero.")
        signo = -1 if m["delta"] > 0 else (1 if m["delta"] < 0 else 0)
        registrar("anulacion", m["donacion_id"], m["cantidad"], signo, motivo=form_value("motivo"), refiere_a=id)
    return _accion(id, hacer, "Anulación solicitada. Otra persona debe aprobarla.")


@bp.post("/<int:id>/devolver")
@requiere("inventario.ajustar")
def devolver(id):
    def hacer(m):
        tipo = form_value("tipo", opcion(["devolucion", "perdida"]))
        cantidad = form_value("cantidad", numero)
        # Solo los préstamos aprobados tienen algo por devolver.
        if m["por_devolver"] is None:
            raise ValueError("Este registro no es un préstamo activo.")
        if get_db().execute(
            "SELECT 1 FROM movimientos WHERE refiere_a=%s AND tipo='anulacion' AND estado='pendiente'", (id,)
        ).fetchone():
            raise ValueError("Este préstamo tiene una anulación en curso.")
        if cantidad > m["por_devolver"]:
            raise ValueError(f"Solo quedan {num(m['por_devolver'])} por devolver.")
        motivo = form_value("motivo") if tipo == "perdida" else (request.form.get("motivo", "").strip() or None)
        registrar(tipo, m["donacion_id"], cantidad, 1 if tipo == "devolucion" else 0, persona=m["persona"], motivo=motivo, refiere_a=id)
    return _accion(id, hacer, "Registrado. Si es una devolución, abre el registro y sube la foto.")


# ---------------------------------------------------------------- nuevos registros
@bp.route("/entrega", methods=["GET", "POST"])
@requiere("movimientos.registrar")
def entrega():
    db = get_db()
    if request.method == "POST":
        try:
            documento = form_value("documento")
            familia = db.execute("SELECT * FROM familias WHERE documento=%s", (documento,)).fetchone()
            if familia is None:
                raise ValueError("No hay una familia registrada con ese documento.")
            fecha = form_value("fecha", a_fecha)
            if not hoy() - timedelta(days=365) <= fecha <= hoy():
                raise ValueError("La fecha no puede ser futura ni de hace más de un año.")
            reciente = db.execute(
                """SELECT MAX(fecha) AS f FROM movimientos WHERE familia_id=%s AND tipo='entrega'
                   AND estado IN ('pendiente','aprobado') AND fecha >= %s""",
                (familia["id"], fecha - timedelta(days=DIAS_ENTREGA_RECIENTE)),
            ).fetchone()["f"]
            id = registrar(
                "entrega", form_value("producto", entero), form_value("cantidad", numero), -1,
                fecha=fecha, familia_id=familia["id"], persona=form_value("responsable"),
            )
            db.commit()
            flash("Entrega registrada y cantidad reservada. Cuando la entregues, sube aquí la foto.", "ok")
            if reciente:
                flash(f"Atención: esta familia ya tiene una entrega del {reciente}.", "warn")
            return redirect(url_for("movimientos.detalle", id=id))
        except ValueError as e:
            db.rollback()
            flash(str(e), "bad")
    familias = db.execute("SELECT documento, sector, integrantes FROM familias ORDER BY documento").fetchall() if puede("familias.ver") else []
    lotes = db.execute(
        """SELECT * FROM donaciones WHERE activo AND tipo='consumible' AND cantidad > 0
           AND (fecha_vencimiento IS NULL OR fecha_vencimiento >= %s) ORDER BY fecha_vencimiento, producto""",
        (hoy(),),
    ).fetchall()
    return render_template("entrega_form.html", form=request.form, familias=familias, lotes=lotes, hoy=hoy(), elegido=request.args.get("producto"))


def _form_lote(id, plantilla, exito, hacer):
    db = get_db()
    lote = db.execute("SELECT * FROM donaciones WHERE id=%s", (id,)).fetchone()
    if lote is None:
        abort(404)
    if request.method == "POST":
        try:
            nuevo = hacer()
            db.commit()
            flash(exito, "ok")
            return redirect(url_for("movimientos.detalle", id=nuevo))
        except ValueError as e:
            db.rollback()
            flash(str(e), "bad")
    return render_template(plantilla, lote=lote, form=request.form)


@bp.route("/ajuste/<int:id>", methods=["GET", "POST"])
@requiere("inventario.ajustar")
def ajuste(id):
    return _form_lote(id, "ajuste_form.html", "Ajuste registrado. Otra persona debe aprobarlo.", lambda: registrar(
        "ajuste", id, form_value("cantidad", numero), 1 if form_value("sentido", opcion(["sumar", "restar"])) == "sumar" else -1,
        motivo=form_value("motivo"),
    ))


@bp.route("/prestamo/<int:id>", methods=["GET", "POST"])
@requiere("inventario.ajustar")
def prestamo(id):
    return _form_lote(id, "prestamo_form.html", "Préstamo registrado y equipo reservado. Sube la foto al entregarlo.", lambda: registrar(
        "prestamo", id, form_value("cantidad", numero), -1, persona=form_value("persona"),
        motivo=request.form.get("motivo", "").strip() or None,
    ))
