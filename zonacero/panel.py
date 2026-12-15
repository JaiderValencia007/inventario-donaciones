"""Página de inicio: lo que necesita atención ahora."""
from datetime import timedelta

from flask import render_template
from flask_login import current_user

from . import certificados, emergencias, identidad, movimientos
from .db import get_db
from .permisos import puede
from .util import hoy

DIAS_POR_VENCER = 7
# ponytail: un mismo umbral para todo; si hace falta, poner un mínimo por producto.
FRACCION_STOCK_BAJO = 0.2


def stock_bajo():
    # Suma los lotes con el mismo nombre y cuenta solo lo que todavía se puede usar.
    return get_db().execute(
        """SELECT min(d.producto) AS producto, d.unidad,
                  sum(CASE WHEN d.fecha_vencimiento < %(hoy)s THEN 0 ELSE d.cantidad END) AS disponible,
                  sum(CASE WHEN d.fecha_vencimiento < %(hoy)s THEN d.cantidad ELSE 0 END) AS vencido
           FROM donaciones d
           CROSS JOIN LATERAL (SELECT COALESCE(sum(cantidad),0) AS total FROM movimientos
                               WHERE donacion_id = d.id AND tipo='recepcion' AND estado='aprobado') r
           WHERE d.activo GROUP BY lower(d.producto), d.unidad
           HAVING sum(CASE WHEN d.fecha_vencimiento < %(hoy)s THEN 0 ELSE d.cantidad END) <= %(f)s * sum(r.total)
           ORDER BY 3, 1 LIMIT 20""",
        {"hoy": hoy(), "f": FRACCION_STOCK_BAJO},
    ).fetchall()


def mostrar():
    from . import ofrecidas  # aquí: ofrecidas usa donar, que usa este módulo
    db = get_db()
    por_vencer = db.execute(
        """SELECT * FROM donaciones WHERE activo AND cantidad > 0 AND fecha_vencimiento <= %s
           ORDER BY fecha_vencimiento, producto LIMIT 20""",
        (hoy() + timedelta(days=DIAS_POR_VENCER),),
    ).fetchall()
    prestamos = db.execute(
        f"SELECT * FROM ({movimientos.CONSULTA}) x WHERE por_devolver > 0 ORDER BY fecha LIMIT 20"
    ).fetchall() if puede("movimientos.ver_todos") else []
    compromisos = db.execute(
        f"""SELECT x.cantidad, n.nombre, n.unidad, e.id AS emergencia_id, e.referencia
            FROM (SELECT * FROM compromisos WHERE usuario_id=%s AND movimiento_id IS NULL AND {emergencias.VIVO}) x
            JOIN necesidades n ON n.id = x.necesidad_id JOIN emergencias e ON e.id = n.emergencia_id ORDER BY x.id""",
        (current_user.id,),
    ).fetchall()
    return render_template(
        "panel.html", emergencias=emergencias.listar_activas()[:5], por_aprobar=movimientos.pendientes(),
        sin_verificar=emergencias.por_verificar(), por_vencer=por_vencer, stock_bajo=stock_bajo(), certificados=certificados.por_revisar(), prestamos=prestamos,
        por_revisar=identidad.solicitudes(), presencia=emergencias.mi_presencia(), compromisos=compromisos,
        donaciones=[o for o in ofrecidas.mias(5) if o["estado"] != "cancelada"],
    )


def mostrar_ciudadano():
    from . import ofrecidas
    reportes = get_db().execute(
        "SELECT * FROM emergencias WHERE reportada_por=%s ORDER BY id DESC LIMIT 5", (current_user.id,)
    ).fetchall()
    return render_template("inicio.html", reportes=reportes, donaciones=ofrecidas.mias(5))
