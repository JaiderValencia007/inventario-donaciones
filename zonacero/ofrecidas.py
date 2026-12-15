"""Donaciones ofrecidas desde la app: el donante registra qué quiere donar, un voluntario la recoge con fotos
y en el punto otra persona la aprueba. Solo entonces suma al inventario (eso lo hace movimientos).

Se puede donar sin cuenta con nombre y teléfono. El teléfono queda guardado solo como un código (HMAC) que no se
puede volver a leer; si la persona crea una cuenta con ese teléfono, ve sus donaciones en «Mis donaciones»."""
import hashlib
import hmac
import re
import secrets

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user

from . import donar, fotos, limiter, movimientos
from .auth import CONSENTIMIENTO
from .avisos import avisar
from .db import auditar, get_db
from .permisos import PERMISOS, publico, puede, requiere
from .util import CATEGORIAS, CON_VENCIMIENTO, UNIDADES, fecha, form_value, hoy, num, numero, opcion

bp = Blueprint("ofrecidas", __name__)

MODOS = {"recoger": "Que la recojan", "llevar": "La llevo yo al punto"}
ABIERTAS = ("por_recoger", "asignada", "por_recibir")  # todavía no llega al punto
MAX_ABIERTAS = 5  # por donante (con cuenta) o por teléfono (sin cuenta)
MAX_CANTIDAD = 100000
TELEFONO = r"\+?[0-9 ]{7,15}"

CONSULTA = """
    SELECT o.*, COALESCE(d.nombre, o.donante_nombre) AS donante, r.nombre AS recoge, m.estado AS mov_estado, m.motivo_rechazo
    FROM ofrecidas o
    LEFT JOIN usuarios d ON d.id = o.donante_id
    LEFT JOIN usuarios r ON r.id = o.recoge_id
    LEFT JOIN movimientos m ON m.id = o.movimiento_id
"""


def clave_telefono(telefono):
    """Código del teléfono para reconocer al donante sin guardar el número. Ignora espacios y el +57."""
    digitos = re.sub(r"\D", "", telefono or "")
    if len(digitos) == 12 and digitos.startswith("57"):
        digitos = digitos[2:]
    if not digitos:
        return None
    return hmac.new(str(current_app.secret_key).encode(), digitos.encode(), hashlib.sha256).hexdigest()


def _mi_clave():
    return clave_telefono(getattr(current_user, "telefono", "")) if current_user.is_authenticated else None


def _de_quien(o):
    """'cuenta' si la registré con mi cuenta, 'telefono' si la doné sin cuenta con el teléfono de mi cuenta."""
    if not current_user.is_authenticated:
        return None
    if o["donante_id"] == current_user.id:
        return "cuenta"
    if o["donante_id"] is None and o["donante_clave"] and o["donante_clave"] == _mi_clave():
        return "telefono"
    return None


def etapa(o):
    """En qué va la donación, para mostrarla: (texto, color)."""
    if o["estado"] == "registrada":
        return {
            "pendiente": ("Por aprobar en bodega", "warn"),
            "aprobado": ("Recibida en bodega", "ok"),
            "rechazado": ("No se recibió", "bad"),
            "anulado": ("Anulada", "bad"),
        }.get(o["mov_estado"], ("Registrada", "info"))
    return {
        "por_recoger": ("Pendiente de recoger", "warn"),
        "asignada": ("Alguien la recogerá", "info"),
        "por_recibir": ("La lleva el donante", "info"),
        "cancelada": ("Cancelada", "neutro"),
    }[o["estado"]]


def por_recoger():
    """Cuántas esperan a alguien que las recoja, más las que tengo yo. Para el número del menú."""
    if not puede("recogidas.recoger"):
        return 0
    return get_db().execute(
        "SELECT count(*) AS n FROM ofrecidas WHERE estado='por_recoger' OR (estado='asignada' AND recoge_id=%s)", (current_user.id,)
    ).fetchone()["n"]


def mias(limite=None):
    """Las que registré con mi cuenta y las que doné antes sin cuenta con este mismo teléfono."""
    return get_db().execute(
        CONSULTA + " WHERE o.donante_id=%s OR (o.donante_id IS NULL AND o.donante_clave=%s) ORDER BY o.id DESC"
        + (f" LIMIT {int(limite)}" if limite else ""),
        (current_user.id, _mi_clave()),
    ).fetchall()


def _oferta(id, bloquear=False):
    db = get_db()
    if bloquear:
        db.execute("SELECT 1 FROM ofrecidas WHERE id=%s FOR UPDATE", (id,))
    o = db.execute(CONSULTA + " WHERE o.id=%s", (id,)).fetchone()
    if o is None or not (_de_quien(o) or puede("recogidas.recoger")):
        abort(404)  # a quien no le toca ni siquiera se le confirma que existe
    return o


def _por_token(token, bloquear=False):
    db = get_db()
    if bloquear:
        db.execute("SELECT 1 FROM ofrecidas WHERE seguimiento=%s FOR UPDATE", (token,))
    o = db.execute(CONSULTA + " WHERE o.seguimiento=%s", (token,)).fetchone() if len(token) < 60 else None
    if o is None:
        abort(404)
    return o


def _texto(o, cantidad=None):
    return f"{num(cantidad or o['cantidad'])} {o['unidad']} de {o['producto']}"


def _limpiar(o):
    """La dirección, el teléfono y la foto del donante ya no hacen falta. No hace commit."""
    get_db().execute("UPDATE ofrecidas SET direccion='', telefono='', foto=NULL WHERE id=%s", (o["id"],))
    if o["foto"]:
        fotos.borrar([o["foto"]])


def _punto():
    punto = donar.leer_punto()
    return punto if punto and punto["recibiendo"] else None


# ---------------------------------------------------------------- donante
@bp.route("/donar/quiero", methods=["GET", "POST"])
@publico  # con cuenta o sin ella: sin cuenta pide nombre, teléfono y la autorización de datos
@limiter.limit("10 per hour", methods=["POST"])
def quiero():
    db = get_db()
    punto = _punto()
    modos = MODOS if punto else {"recoger": MODOS["recoger"]}  # sin punto publicado no hay a dónde llevarla
    con_cuenta = current_user.is_authenticated
    if request.method == "POST":
        try:
            datos = _datos_donante(modos, con_cuenta)
            if con_cuenta:
                nombre = current_user.nombre
                datos |= {"yo": current_user.id, "donante_nombre": "", "donante_clave": None, "seguimiento": None, "consentimiento": ""}
                abiertas = db.execute("SELECT count(*) AS n FROM ofrecidas WHERE donante_id=%s AND estado = ANY(%s)",
                                      (current_user.id, list(ABIERTAS))).fetchone()["n"]
            else:
                nombre = form_value("nombre")[:100]
                if not request.form.get("acepto"):
                    raise ValueError("Debes autorizar el tratamiento de tus datos para registrar la donación.")
                datos |= {"yo": None, "donante_nombre": nombre, "donante_clave": clave_telefono(datos["telefono"]),
                          "seguimiento": secrets.token_urlsafe(16), "consentimiento": CONSENTIMIENTO}
                abiertas = db.execute("SELECT count(*) AS n FROM ofrecidas WHERE donante_clave=%s AND estado = ANY(%s)",
                                      (datos["donante_clave"], list(ABIERTAS))).fetchone()["n"]
            if abiertas >= MAX_ABIERTAS:
                raise ValueError(f"Ya tienes {MAX_ABIERTAS} donaciones en curso. Espera a que lleguen al punto para registrar otra.")
            imagen = fotos.leer_fotos("foto")[:1]
            datos["foto"] = fotos.guardar(imagen)[0] if imagen else None
            id = db.execute(
                """INSERT INTO ofrecidas (donante_id,donante_nombre,donante_clave,seguimiento,consentimiento,producto,categoria,
                                          cantidad,unidad,vence,nota,foto,modo,direccion,telefono,cuando,estado)
                   VALUES (%(yo)s,%(donante_nombre)s,%(donante_clave)s,%(seguimiento)s,%(consentimiento)s,%(producto)s,%(categoria)s,
                           %(cantidad)s,%(unidad)s,%(vence)s,%(nota)s,%(foto)s,%(modo)s,%(direccion)s,%(telefono)s,%(cuando)s,%(estado)s)
                   RETURNING id""",
                datos | {"estado": "por_recoger" if datos["modo"] == "recoger" else "por_recibir"},
            ).fetchone()["id"]
            auditar("ofrecer donación" if con_cuenta else "ofrecer donación sin cuenta", "donación ofrecida", id,
                    despues={k: datos[k] for k in ("producto", "cantidad", "unidad", "modo")})
            url = url_for("ofrecidas.detalle", id=id)
            if datos["modo"] == "recoger":
                avisar(f"Donación para recoger: {_texto(datos)}.", url, roles=PERMISOS["recogidas.recoger"])
            else:
                avisar(f"{nombre} llevará al punto {_texto(datos)}.", url, roles=PERMISOS["recogidas.gestionar"])
            db.commit()
            flash("¡Gracias! Registramos tu donación." + (" Te avisaremos cuando alguien vaya a recogerla." if datos["modo"] == "recoger" and con_cuenta
                  else " Te llamaremos para acordar cuándo pasar." if datos["modo"] == "recoger" else " Llévala al punto en el horario de atención."), "ok")
            return redirect(url if con_cuenta else url_for("ofrecidas.seguir", token=datos["seguimiento"]))
        except ValueError as e:
            db.rollback()
            flash(str(e), "bad")
    filas = donar.leer_lista()
    return render_template(
        "quiero.html", form=request.form, punto=punto, modos=modos, con_cuenta=con_cuenta, categorias=CATEGORIAS, unidades=UNIDADES,
        urgente=[f["producto"] for f in filas if f["nivel"] == "urgente"], sirve=[f["producto"] for f in filas if f["nivel"] == "sirve"],
        telefono=getattr(current_user, "telefono", "") or "", hoy=hoy(),
    )


def _datos_donante(modos, con_cuenta):
    modo = form_value("modo", opcion(modos))
    datos = {
        "producto": form_value("producto")[:100],
        "categoria": form_value("categoria", opcion(CATEGORIAS)),
        "cantidad": form_value("cantidad", numero),
        "unidad": form_value("unidad", opcion(UNIDADES)),
        "vence": form_value("vence", fecha) if request.form.get("vence", "").strip() else None,
        "nota": request.form.get("nota", "").replace("\x00", "").strip()[:300],
        "modo": modo,
        "direccion": "", "telefono": "",
        "cuando": request.form.get("cuando", "").replace("\x00", "").strip()[:120],
    }
    if not 0 < datos["cantidad"] <= MAX_CANTIDAD:
        raise ValueError("Revisa la cantidad.")
    if datos["vence"] and datos["vence"] < hoy():
        raise ValueError("Ese producto ya está vencido: no lo podemos recibir.")
    if modo == "recoger" or not con_cuenta:  # sin cuenta, el teléfono es la única forma de contactarlo
        datos["telefono"] = form_value("telefono")
        if not re.fullmatch(TELEFONO, datos["telefono"]):
            raise ValueError("El teléfono debe tener entre 7 y 15 dígitos.")
    if modo == "recoger":
        datos["direccion"] = form_value("direccion")[:200]
        if not datos["cuando"]:
            raise ValueError("Cuéntanos cuándo pueden pasar a recogerla.")
    return datos


@bp.get("/donar/mias")
@requiere("donar.ofrecer")
def mis_donaciones():
    return render_template("mis_donaciones.html", rows=mias())


@bp.get("/donar/seguir/<token>")
@publico  # el enlace secreto que recibe quien dona sin cuenta
def seguir(token):
    o = _por_token(token)
    punto = _punto()
    return render_template("seguir.html", o=o, etapa=etapa(o), enlace=url_for("ofrecidas.seguir", token=token, _external=True),
                           punto_txt=f"Llévala a {punto['lugar']}, {punto['horario']}." if punto else "")


@bp.post("/donar/seguir/<token>/cancelar")
@publico
@limiter.limit("20 per hour")
def cancelar_sin_cuenta(token):
    db = get_db()
    o = _por_token(token, bloquear=True)
    if o["estado"] in ABIERTAS:
        _cancelar(o, "El donante la canceló.", True)
        db.commit()
        flash("Donación cancelada.", "ok")
    else:
        flash("Esta donación ya no se puede cancelar.", "bad")
    return redirect(url_for("ofrecidas.seguir", token=token))


# ---------------------------------------------------------------- recogedores
@bp.get("/recogidas")
@requiere("recogidas.recoger")
def lista():
    db = get_db()
    todas = db.execute(
        CONSULTA + " WHERE o.estado = ANY(%s) OR (o.estado='registrada' AND m.estado='pendiente') ORDER BY o.creada_en",
        (list(ABIERTAS),),
    ).fetchall()
    gestiona = puede("recogidas.gestionar")
    return render_template(
        "recogidas.html",
        libres=[o for o in todas if o["estado"] == "por_recoger"],
        mias=[o for o in todas if o["estado"] == "asignada" and o["recoge_id"] == current_user.id],
        otras=[o for o in todas if o["estado"] == "asignada" and o["recoge_id"] != current_user.id] if gestiona else [],
        llegan=[o for o in todas if o["estado"] == "por_recibir"] if gestiona else [],
        por_aprobar=[o for o in todas if o["estado"] == "registrada"] if gestiona else [],
    )


@bp.get("/recogidas/<int:id>")
@requiere("donar.ofrecer")
def detalle(id):
    o = _oferta(id)
    punto = _punto()
    punto_txt = f"Llévala a {punto['lugar']}, {punto['horario']}." if punto else ""
    return render_template("recogida.html", o=o, etapa=etapa(o), de_quien=_de_quien(o), categorias=CATEGORIAS, hoy=hoy(), punto_txt=punto_txt)


@bp.get("/recogidas/<int:id>/foto")
@requiere("donar.ofrecer")
def foto(id):
    o = _oferta(id)
    if not o["foto"] or (_de_quien(o) == "telefono" and not puede("recogidas.recoger")):
        abort(404)
    return fotos.mostrar(o["foto"])


def _cambiar(id, hacer):
    """Bloquea la oferta, aplica el cambio y guarda. Los errores se muestran en la misma página."""
    db = get_db()
    try:
        hacer(_oferta(id, bloquear=True))
        db.execute("UPDATE ofrecidas SET actualizada_en=now() WHERE id=%s", (id,))
        db.commit()
    except ValueError as e:
        db.rollback()
        flash(str(e), "bad")
    return redirect(url_for("ofrecidas.detalle", id=id))


@bp.post("/recogidas/<int:id>/tomar")
@requiere("recogidas.recoger")
def tomar(id):
    def hacer(o):
        if o["estado"] != "por_recoger":
            raise ValueError("Otra persona ya la va a recoger." if o["estado"] == "asignada" else "Esta donación ya no está pendiente de recoger.")
        if _de_quien(o):
            raise ValueError("No puedes recoger tu propia donación: otra persona debe recibirla.")
        get_db().execute("UPDATE ofrecidas SET estado='asignada', recoge_id=%s WHERE id=%s", (current_user.id, o["id"]))
        auditar("tomar recogida", "donación ofrecida", o["id"], {"estado": o["estado"]}, {"estado": "asignada"})
        avisar(f"{current_user.nombre} recogerá tu donación de {o['producto']}. Te llamará para acordar.", url_for("ofrecidas.detalle", id=o["id"]), [o["donante_id"]])
        flash("Quedó a tu nombre. Llama al donante para acordar la hora.", "ok")
    return _cambiar(id, hacer)


@bp.post("/recogidas/<int:id>/soltar")
@requiere("recogidas.recoger")
def soltar(id):
    def hacer(o):
        if o["estado"] != "asignada" or not (o["recoge_id"] == current_user.id or puede("recogidas.gestionar")):
            raise ValueError("Esta recogida no está a tu nombre.")
        get_db().execute("UPDATE ofrecidas SET estado='por_recoger', recoge_id=NULL WHERE id=%s", (o["id"],))
        auditar("soltar recogida", "donación ofrecida", o["id"], {"recoge_id": o["recoge_id"]}, {"recoge_id": None})
        url = url_for("ofrecidas.detalle", id=o["id"])
        avisar(f"Buscamos a otra persona para recoger tu donación de {o['producto']}.", url, [o["donante_id"]])
        avisar(f"Donación para recoger otra vez: {_texto(o)}.", url, roles=PERMISOS["recogidas.recoger"])
        flash("Listo: quedó libre para que otra persona la recoja.", "ok")
    return _cambiar(id, hacer)


@bp.post("/recogidas/<int:id>/registrar")
@requiere("recogidas.recoger")
def registrar(id):
    """Quien la recogió (o bodega, si la trajo el donante) sube fotos y la cantidad real. Queda una recepción pendiente."""
    def hacer(o):
        if o["estado"] == "asignada":
            if o["recoge_id"] != current_user.id:
                raise ValueError("Solo quien la recoge puede registrar la recogida.")
        elif o["estado"] == "por_recibir":
            if not puede("recogidas.gestionar"):
                raise ValueError("La llegada al punto la registra la bodega.")
            if _de_quien(o):
                raise ValueError("Otra persona debe registrar la llegada de tu donación.")
        else:
            raise ValueError("Esta donación no se puede registrar ahora." if o["estado"] != "por_recoger" else "Primero toma la recogida.")
        db = get_db()
        cantidad = form_value("cantidad", numero)
        if not 0 < cantidad <= MAX_CANTIDAD:
            raise ValueError("Revisa la cantidad.")
        categoria = form_value("categoria", opcion(CATEGORIAS))
        vence = form_value("vence", fecha) if request.form.get("vence", "").strip() else None
        if categoria in CON_VENCIMIENTO and vence is None:
            raise ValueError(f"La fecha de vencimiento es obligatoria en «{categoria}». Mírala en el empaque.")
        if vence and vence < hoy():
            raise ValueError("Está vencido: no se puede recibir. Cancela la donación y explícale al donante.")
        imagenes = fotos.leer_fotos()
        if not imagenes:
            raise ValueError("Sube al menos una foto de lo que recibiste.")
        rutas = fotos.guardar(imagenes)
        lote = db.execute(
            """INSERT INTO donaciones (producto,categoria,cantidad,unidad,donante,fecha_recepcion,fecha_vencimiento,tipo,registrado_por)
               VALUES (%s,%s,0,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (o["producto"], categoria, o["unidad"], o["donante"], hoy(), vence,
             "equipo" if categoria == "Equipos de rescate" else "consumible", current_user.id),
        ).fetchone()["id"]
        mov = movimientos.registrar("recepcion", lote, cantidad, 1)
        movimientos.guardar_evidencias(mov, rutas)
        db.execute(
            "UPDATE ofrecidas SET estado='registrada', movimiento_id=%s, recoge_id=COALESCE(recoge_id,%s) WHERE id=%s",
            (mov, current_user.id, o["id"]),
        )
        _limpiar(o)
        auditar("registrar recogida" if o["estado"] == "asignada" else "registrar llegada", "donación ofrecida", o["id"],
                {"estado": o["estado"]}, {"estado": "registrada", "movimiento": mov, "cantidad": cantidad})
        recogida = o["estado"] == "asignada"
        avisar(("Recogimos tu donación: va camino al punto." if recogida else "Tu donación llegó al punto.") + " Falta que la revise otra persona.",
               url_for("ofrecidas.detalle", id=o["id"]), [o["donante_id"]])
        avisar(f"Por aprobar: {_texto(o, cantidad)} donada por {o['donante']}" + (f", la trae {current_user.nombre}." if recogida else "."),
               url_for("movimientos.detalle", id=mov), roles=PERMISOS["movimientos.aprobar"])
        flash("Registrado. Sumará al inventario cuando otra persona lo apruebe en el punto." if recogida
              else "Registrado. Otra persona debe aprobarlo para que sume al inventario.", "ok")
    return _cambiar(id, hacer)


@bp.post("/recogidas/<int:id>/cancelar")
@requiere("donar.ofrecer")
def cancelar(id):
    def hacer(o):
        if o["estado"] not in ABIERTAS:
            raise ValueError("Esta donación ya no se puede cancelar.")
        es_donante = o["donante_id"] == current_user.id
        if not (es_donante or puede("recogidas.gestionar")):
            abort(403)
        _cancelar(o, "El donante la canceló." if es_donante else form_value("motivo")[:200], es_donante)
        flash("Donación cancelada.", "ok")
    return _cambiar(id, hacer)


def _cancelar(o, motivo, por_donante):
    """No hace commit. Si no la canceló el donante, se le avisa (cuando tiene cuenta)."""
    get_db().execute("UPDATE ofrecidas SET estado='cancelada', motivo=%s, actualizada_en=now() WHERE id=%s", (motivo, o["id"]))
    _limpiar(o)
    auditar("cancelar donación ofrecida", "donación ofrecida", o["id"], {"estado": o["estado"]}, {"estado": "cancelada", "motivo": motivo})
    url = url_for("ofrecidas.detalle", id=o["id"])
    if not por_donante:
        avisar(f"Tu donación de {o['producto']} no se recogerá. Motivo: {motivo}", url, [o["donante_id"]])
    if o["recoge_id"] and o["recoge_id"] != getattr(current_user, "id", None):
        avisar(f"Ya no hay que recoger la donación de {o['producto']}.", url, [o["recoge_id"]])


# ---------------------------------------------------------------- lo llama movimientos al resolver la recepción
def al_resolver(movimiento_id, estado, motivo):
    """Avisa al donante cómo terminó. Si quien registró canceló su registro, la donación vuelve a su paso anterior. No hace commit."""
    db = get_db()
    o = db.execute("SELECT * FROM ofrecidas WHERE movimiento_id=%s", (movimiento_id,)).fetchone()
    if o is None:
        return
    url = url_for("ofrecidas.detalle", id=o["id"])
    if estado == "aprobado":
        avisar(f"¡Gracias! Tu donación de {o['producto']} ya está en la bodega y servirá para ayudar a las familias.", url, [o["donante_id"]])
    elif estado == "rechazado":
        avisar(f"Tu donación de {o['producto']} no se pudo recibir. Motivo: {motivo}", url, [o["donante_id"]])
    elif estado == "cancelado":
        db.execute(
            """UPDATE ofrecidas SET estado = CASE WHEN modo='recoger' THEN 'asignada' ELSE 'por_recibir' END,
                   recoge_id = CASE WHEN modo='recoger' THEN recoge_id END, movimiento_id=NULL, actualizada_en=now() WHERE id=%s""",
            (o["id"],),
        )
