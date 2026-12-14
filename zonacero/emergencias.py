"""Emergencias: reportes con ubicación, pedidos de ayuda, compromisos y despachos."""
import time
import uuid
from datetime import datetime, timedelta
from math import asin, cos, radians, sin, sqrt

import psycopg
from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from . import certificados, fotos, movimientos
from .avisos import avisar
from .db import auditar, get_db
from .permisos import PERMISOS, puede, requiere
from .util import BOGOTA, UNIDADES, entero, form_value, hora, hoy, num, numero, opcion, unid

bp = Blueprint("emergencias", __name__, url_prefix="/emergencias")

TIPOS = {
    "medica": "Emergencia médica",
    "accidente": "Accidente de tránsito",
    "incendio": "Incendio",
    "inundacion": "Inundación",
    "deslizamiento": "Deslizamiento",
    "colapso": "Colapso de estructura",
    "sismo": "Sismo",
    "otro": "Otra",
}
GRAVEDADES = {  # texto, color en el mapa
    "critica": ("Crítica", "#7f1d1d"),
    "alta": ("Alta", "#c0262d"),
    "media": ("Media", "#b45309"),
    "baja": ("Baja", "#3f9c2a"),
}
ESTADOS = {
    "reportada": ("Sin verificar", "warn"),
    "verificada": ("Verificada", "info"),
    "en_atencion": ("En atención", "info"),
    "cerrada": ("Cerrada", "neutro"),
    "descartada": ("Descartada", "neutro"),
    "duplicada": ("Duplicada", "neutro"),
}
CAMBIOS = {  # a qué estados se puede pasar desde cada uno, y cómo se llama el botón
    "reportada": {"verificada": "Verificar", "duplicada": "Marcar como duplicada", "descartada": "Descartar"},
    "verificada": {"en_atencion": "Pasar a atención", "cerrada": "Cerrar", "descartada": "Descartar"},
    "en_atencion": {"cerrada": "Cerrar"},
    "cerrada": {"en_atencion": "Reabrir"},
    "descartada": {"reportada": "Recuperar"},
    "duplicada": {"reportada": "Recuperar"},
}
ACTIVAS = ["reportada", "verificada", "en_atencion"]
ABIERTAS = ["verificada", "en_atencion"]  # aceptan pedidos y compromisos
OCULTAS = ["descartada", "duplicada"]
METROS_DUPLICADO = 200
REPORTES_POR_HORA = 5
DISTANCIAS = [1, 2, 5, 10, 20]  # km que un voluntario puede elegir

# Un compromiso cuenta mientras tenga movimiento reciente; lo que ya salió de bodega no vence.
VIVO = "estado IN ('comprometido','en_camino') AND (movimiento_id IS NOT NULL OR actualizado_en > now() - interval '2 hours')"

NECESIDADES = f"""
    SELECT n.*, c.recibido, c.camino, greatest(n.cantidad - c.recibido - c.camino, 0) AS falta
    FROM necesidades n
    CROSS JOIN LATERAL (
        SELECT COALESCE(sum(recibida) FILTER (WHERE estado = 'recibido'), 0) AS recibido,
               COALESCE(sum(cantidad) FILTER (WHERE {VIVO}), 0) AS camino
        FROM compromisos WHERE necesidad_id = n.id
    ) c
"""


# ---------------------------------------------------------------- reglas
def metros(lat1, lng1, lat2, lng2):
    """Distancia entre dos puntos (fórmula del haversine)."""
    a1, a2 = radians(lat1), radians(lat2)
    h = sin((a2 - a1) / 2) ** 2 + cos(a1) * cos(a2) * sin(radians(lng2 - lng1) / 2) ** 2
    return 2 * 6371000 * asin(sqrt(h))


def por_verificar():
    """Reportes sin verificar (para el menú de quienes coordinan)."""
    if not puede("emergencias.gestionar"):
        return 0
    return get_db().execute("SELECT count(*) AS n FROM emergencias WHERE estado='reportada'").fetchone()["n"]


def anotar(id, texto, antes=None, despues=None):
    get_db().execute(
        "INSERT INTO emergencia_historial (emergencia_id,usuario_id,texto) VALUES (%s,%s,%s)", (id, current_user.id, texto)
    )
    auditar(texto, "emergencia", id, antes, despues)


def _emergencia(id, bloquear=False):
    """La emergencia, si existe y el usuario puede verla. Bloquearla ordena los cambios simultáneos."""
    e = get_db().execute("SELECT * FROM emergencias WHERE id=%s" + (" FOR UPDATE" if bloquear else ""), (id,)).fetchone()
    if e is None or (e["estado"] in OCULTAS and not puede("emergencias.gestionar") and e["reportada_por"] != current_user.id):
        abort(404)
    return e


def _dirige(e):
    """Coordina todas las emergencias o es líder de esta."""
    return puede("emergencias.gestionar") or (e["lider_id"] == current_user.id and puede("emergencias.responder"))


def _exigir_abierta(e):
    if e["estado"] not in ABIERTAS:
        raise ValueError("Esta emergencia no está verificada o ya se cerró.")


def _accion(id, hacer, exito):
    e = _emergencia(id, bloquear=True)
    try:
        hacer(e)
        get_db().commit()
        flash(exito, "ok")
    except ValueError as error:
        get_db().rollback()
        flash(str(error), "bad")
    return redirect(url_for("emergencias.detalle", id=id))


def _de_necesidad(id):
    fila = get_db().execute("SELECT emergencia_id FROM necesidades WHERE id=%s", (id,)).fetchone()
    return fila["emergencia_id"] if fila else abort(404)


def _de_compromiso(id):
    fila = get_db().execute("SELECT necesidad_id FROM compromisos WHERE id=%s", (id,)).fetchone()
    return _de_necesidad(fila["necesidad_id"]) if fila else abort(404)


def _necesidad_activa(id):
    n = get_db().execute(NECESIDADES + " WHERE n.id=%s", (id,)).fetchone()
    if not n["activa"]:
        raise ValueError("Este pedido ya se canceló.")
    return n


def _url(id):
    return url_for("emergencias.detalle", id=id)


def _nombre(e):
    return f"{TIPOS[e['tipo']]} en {e['referencia']}"


def _voluntarios(e, cerca):
    """Voluntarios a los que les interesa esta emergencia (cerca=True) o que pidieron solo las de otra zona."""
    filas = get_db().execute("SELECT id,zona_lat,zona_lng,zona_km FROM usuarios WHERE activo AND rol='voluntario'").fetchall()
    return [
        f["id"] for f in filas
        if cerca == (f["zona_km"] is None or metros(e["lat"], e["lng"], f["zona_lat"], f["zona_lng"]) <= f["zona_km"] * 1000)
    ]


def _avisar_respuesta(texto, e, usuarios=()):
    """Avisa a quienes pueden responder: bodega y coordinación siempre; los voluntarios, según su zona."""
    roles = PERMISOS["emergencias.responder"] - {"voluntario"}
    if not e["restringida"]:
        usuarios = [*usuarios, *_voluntarios(e, True), *(_voluntarios(e, False) if e["ampliada_en"] else [])]
    avisar(texto, _url(e["id"]), usuarios, roles)


def _avisar_lejanos(texto, e):
    avisar(texto, _url(e["id"]), _voluntarios(e, False), incluir_actor=True)


def mi_presencia():
    """El punto donde está ahora el usuario, si marcó su llegada."""
    return get_db().execute(
        "SELECT p.*, e.referencia FROM presencias p JOIN emergencias e ON e.id = p.emergencia_id WHERE p.usuario_id=%s AND p.salida_en IS NULL",
        (current_user.id,),
    ).fetchone()


# ---------------------------------------------------------------- lo que pasa con el tiempo
_revisado = 0.0


def revisar_cada_minuto():
    """Antes de una petición, como mucho una vez por minuto. Así no hace falta un programa aparte."""
    # ponytail: solo corre si alguien usa la app (el mapa abierto consulta cada 30 s); si hace falta, un cron que pida /healthz.
    global _revisado
    if current_app.testing or time.monotonic() - _revisado < 60 or request.endpoint in (None, "static"):
        return
    _revisado = time.monotonic()
    try:
        revisar_pendientes()
    except Exception:
        get_db().rollback()
        current_app.logger.exception("No se pudieron revisar los pendientes")


def revisar_pendientes():
    """Avisa más lejos si nadie responde, y cuida a quien lleva rato sin dar señales en un punto."""
    db = get_db()
    # Cada UPDATE marca y devuelve a la vez: aunque dos peticiones coincidan, el aviso sale una sola vez.
    for e in db.execute(
        """UPDATE emergencias e SET ampliada_en=now()
           WHERE estado = ANY(%s) AND NOT restringida AND ampliada_en IS NULL AND verificada_en < now() - interval '10 minutes'
             AND NOT EXISTS (SELECT 1 FROM presencias p WHERE p.emergencia_id = e.id)
             AND NOT EXISTS (SELECT 1 FROM compromisos c JOIN necesidades n ON n.id = c.necesidad_id
                             WHERE n.emergencia_id = e.id AND c.estado <> 'cancelado')
           RETURNING *""", (ABIERTAS,),
    ).fetchall():
        _avisar_lejanos(f"Nadie ha respondido todavía: {_nombre(e)}. ¿Puedes ir?", e)
    for campo, espera in (("recordado_en", "1 hour"), ("alertado_en", "90 minutes")):
        for p in db.execute(
            f"""UPDATE presencias p SET {campo}=now() FROM emergencias e, usuarios u
                WHERE p.salida_en IS NULL AND p.{campo} IS NULL AND p.visto_en < now() - %s::interval
                  AND e.id = p.emergencia_id AND u.id = p.usuario_id
                RETURNING p.usuario_id, u.nombre AS persona, e.*""", (espera,),
        ).fetchall():
            if campo == "recordado_en":
                avisar(f"¿Estás bien? Marca que sigues en {p['referencia']} o que ya saliste.", _url(p["id"]), [p["usuario_id"]], incluir_actor=True)
            else:
                avisar(f"{p['persona']} no ha dicho que está bien hace más de una hora, en {p['referencia']}. Llama para confirmar.", _url(p["id"]),
                       [p["lider_id"]] if p["lider_id"] != p["usuario_id"] else [], PERMISOS["emergencias.gestionar"], incluir_actor=True)
    certificados.avisar_vencimientos()
    db.commit()


def _soltar_compromisos(filtro, id):
    """Cancela lo prometido por voluntarios y devuelve a quiénes hay que avisarles. Lo que ya salió de bodega hay que confirmarlo o cancelarlo primero."""
    db = get_db()
    base = f"FROM compromisos c JOIN necesidades n ON n.id = c.necesidad_id WHERE {filtro} = %s AND c.estado IN ('comprometido','en_camino')"
    if db.execute(f"SELECT 1 {base} AND c.movimiento_id IS NOT NULL LIMIT 1", (id,)).fetchone():
        raise ValueError("Hay despachos de bodega sin confirmar. Confirma que llegaron o pide a bodega que los cancele.")
    filas = db.execute(
        f"UPDATE compromisos SET estado='cancelado', actualizado_en=now() WHERE id IN (SELECT c.id {base}) RETURNING usuario_id", (id,)
    ).fetchall()
    return [f["usuario_id"] for f in filas]


# ---------------------------------------------------------------- mapa y detalle
def _listar(estados):
    return get_db().execute(
        """SELECT e.*, (SELECT count(*) FROM necesidades n WHERE n.emergencia_id = e.id AND n.activa) AS pedidos
           FROM emergencias e WHERE estado = ANY(%s)
           ORDER BY array_position(ARRAY['critica','alta','media','baja'], gravedad), id DESC LIMIT 200""",
        (estados,),
    ).fetchall()


def listar_activas():
    return _listar(ACTIVAS)


@bp.get("")
@requiere("emergencias.ver")
def mapa():
    ver = request.args.get("ver")
    estados = ["cerrada"] if ver == "cerradas" else OCULTAS if ver == "descartadas" and puede("emergencias.gestionar") else ACTIVAS
    return render_template("emergencias.html", rows=_listar(estados), ver=ver if estados != ACTIVAS else None)


@bp.get("/lista")
@requiere("emergencias.ver")
def lista():
    """Solo la lista, para que el mapa se actualice solo."""
    return render_template("_emergencias.html", rows=_listar(ACTIVAS))


@bp.get("/<int:id>")
@requiere("emergencias.ver")
def detalle(id):
    e = _emergencia(id)
    db = get_db()
    responde = puede("emergencias.responder")
    personas = {
        u["id"]: u
        for u in db.execute("SELECT id,nombre,telefono FROM usuarios WHERE id = ANY(%s)", ([e["lider_id"], e["reportada_por"]],)).fetchall()
    }
    necesidades = db.execute(NECESIDADES + " WHERE n.emergencia_id=%s AND n.activa ORDER BY n.urgente DESC, n.id", (id,)).fetchall()
    compromisos = db.execute(
        f"""SELECT c.*, u.nombre, u.telefono, ({VIVO.replace('estado', 'c.estado', 1)}) AS vivo FROM compromisos c
            JOIN necesidades n ON n.id = c.necesidad_id JOIN usuarios u ON u.id = c.usuario_id
            WHERE n.emergencia_id=%s AND c.estado <> 'cancelado' ORDER BY c.id""",
        (id,),
    ).fetchall() if responde else []
    lotes = db.execute(
        """SELECT * FROM donaciones WHERE activo AND cantidad > 0 AND (fecha_vencimiento IS NULL OR fecha_vencimiento >= %s)
           ORDER BY producto, fecha_vencimiento""",
        (hoy(),),
    ).fetchall() if responde else []
    for n in necesidades:
        n["compromisos"] = [c for c in compromisos if c["necesidad_id"] == n["id"]]
        # Para despachar sirve cualquier lote en la misma unidad; «hay en bodega» solo cuenta los que se llaman parecido.
        n["lotes"] = [d for d in lotes if n["clase"] == "insumo" and d["unidad"] == n["unidad"]]
        for d in n["lotes"]:
            a, b = n["nombre"].lower(), d["producto"].lower()
            d["parecido"] = a.startswith(b) or b.startswith(a)
        n["en_bodega"] = sum(d["cantidad"] for d in n["lotes"] if d["parecido"])
        n["lotes"] = sorted((dict(d) for d in n["lotes"]), key=lambda d: not d["parecido"])
    presentes = db.execute(
        """SELECT p.*, u.nombre, u.telefono, p.visto_en < now() - interval '1 hour' AS sin_novedad
           FROM presencias p JOIN usuarios u ON u.id = p.usuario_id WHERE p.emergencia_id=%s ORDER BY p.id""", (id,),
    ).fetchall() if responde else []
    historial = db.execute(
        "SELECT h.*, u.nombre FROM emergencia_historial h JOIN usuarios u ON u.id = h.usuario_id WHERE emergencia_id=%s ORDER BY h.id DESC", (id,)
    ).fetchall() if responde else []
    lideres = db.execute(
        "SELECT id,nombre FROM usuarios WHERE activo AND rol = ANY(%s) ORDER BY nombre", (list(PERMISOS["emergencias.responder"]),)
    ).fetchall() if puede("emergencias.gestionar") else []
    return render_template(
        "emergencia.html", e=e, lider=personas.get(e["lider_id"]), reporto=personas.get(e["reportada_por"]),
        necesidades=necesidades, historial=historial, lideres=lideres, dirige=_dirige(e), abierta=e["estado"] in ABIERTAS,
        cambios=CAMBIOS[e["estado"]] if puede("emergencias.gestionar") else {}, unidades=UNIDADES,
        productos=sorted({d["producto"] for d in lotes}), version=_version(id),
        ayudaron=sorted({c["nombre"] for c in compromisos if c["estado"] == "recibido"} | {p["nombre"] for p in presentes if p["salida_en"]}),
        presentes=[p for p in presentes if p["salida_en"] is None], responde=responde,
        por_soltar=len({c["usuario_id"] for c in compromisos if c["estado"] in ("comprometido", "en_camino") and not c["movimiento_id"]}), sellos=certificados.vigentes() if responde else {},
        bloqueado=e["restringida"] and current_user.rol == "voluntario" and not _dirige(e),
    )


def _version(id):
    """Cambia cada vez que pasa algo en la emergencia."""
    return get_db().execute("SELECT COALESCE(max(id),0) AS v FROM emergencia_historial WHERE emergencia_id=%s", (id,)).fetchone()["v"]


@bp.get("/<int:id>/version")
@requiere("emergencias.ver")
def version(id):
    _emergencia(id)
    return str(_version(id)), {"Content-Type": "text/plain", "Cache-Control": "no-store"}


@bp.get("/<int:id>/foto")
@requiere("emergencias.ver")
def foto(id):
    e = _emergencia(id)
    return fotos.mostrar(e["foto"]) if e["foto"] else abort(404)


# ---------------------------------------------------------------- reportar
def _coordenada(campo, minimo, maximo):
    try:
        valor = float(request.form.get(campo, ""))
    except ValueError:
        raise ValueError("Marca en el mapa dónde ocurre la emergencia.")
    if not minimo <= valor <= maximo:
        raise ValueError("La ubicación debe estar en Colombia. Revisa el punto en el mapa.")
    return valor


class HayOtraCerca(ValueError):
    pass


def _reportar(clave=None, nota=""):
    """Crea la emergencia con lo que viene en el formulario y devuelve su id."""
    db = get_db()
    data = {
        "tipo": form_value("tipo", opcion(TIPOS)),
        "gravedad": form_value("gravedad", opcion(GRAVEDADES)),
        "descripcion": request.form.get("descripcion", "").replace("\x00", "").strip()[:1000] + nota,
        "referencia": form_value("referencia")[:200],
        "lat": _coordenada("lat", -4.5, 13.6),
        "lng": _coordenada("lng", -82, -66.8),
        "precision_m": min(form_value("precision", entero), 100000) if request.form.get("precision") else None,
        "afectados": form_value("afectados", entero) if request.form.get("afectados") else None,
    }
    recientes = db.execute(
        "SELECT count(*) AS n FROM emergencias WHERE reportada_por=%s AND reportada_en > now() - interval '1 hour'", (current_user.id,)
    ).fetchone()["n"]
    if recientes >= REPORTES_POR_HORA and not puede("emergencias.gestionar"):
        raise ValueError("Ya hiciste varios reportes en la última hora. Si hay vidas en peligro, llama al 123.")
    cerca = [x for x in _listar(ACTIVAS) if metros(data["lat"], data["lng"], x["lat"], x["lng"]) < METROS_DUPLICADO]
    if cerca and not request.form.get("confirmo"):
        raise HayOtraCerca("Ya hay un reporte cerca de ese punto. Revísalo y, si es otra emergencia, marca la casilla para continuar.")
    rutas = fotos.guardar(fotos.leer_fotos()[:1])
    id = db.execute(
        """INSERT INTO emergencias (tipo,gravedad,descripcion,referencia,lat,lng,precision_m,afectados,foto,reportada_por,clave_envio)
           VALUES (%(tipo)s,%(gravedad)s,%(descripcion)s,%(referencia)s,%(lat)s,%(lng)s,%(precision_m)s,%(afectados)s,%(foto)s,%(yo)s,%(clave)s)
           RETURNING id""",
        data | {"foto": rutas[0] if rutas else None, "yo": current_user.id, "clave": clave},
    ).fetchone()["id"]
    anotar(id, "Reportó la emergencia", despues=data)
    avisar(f"Por verificar: {_nombre(data)}. Gravedad {GRAVEDADES[data['gravedad']][0].lower()}.", _url(id), roles=PERMISOS["emergencias.gestionar"])
    db.commit()
    return id


@bp.route("/nueva", methods=["GET", "POST"])
@requiere("emergencias.ver")
def nueva():
    if request.method == "POST":
        try:
            id = _reportar()
            flash("Emergencia reportada. Un coordinador la verificará.", "ok")
            return redirect(url_for("emergencias.detalle", id=id))
        except ValueError as e:
            get_db().rollback()
            flash(str(e), "bad")
    return render_template("emergencia_form.html", form=request.form, activas=_listar(ACTIVAS), radio=METROS_DUPLICADO)


@bp.post("/sin-senal")
@requiere("emergencias.ver")
def sin_senal():
    """Un reporte que se escribió sin conexión y que el celular envía después. Puede llegar repetido."""
    db = get_db()

    def ya_enviado(clave):
        f = db.execute("SELECT id FROM emergencias WHERE reportada_por=%s AND clave_envio=%s", (current_user.id, clave)).fetchone()
        return jsonify(url=_url(f["id"])) if f else None

    try:
        clave = uuid.UUID(request.form.get("clave", ""))
        if r := ya_enviado(clave):
            return r
        nota = ""
        try:
            escrito = datetime.fromtimestamp(int(request.form.get("escrito", "")) / 1000, BOGOTA)
            if timedelta(0) <= datetime.now(BOGOTA) - escrito < timedelta(days=1):
                nota = f"\n(Escrito sin señal: {hora(escrito)})"
        except (ValueError, OverflowError, OSError):
            pass
        return jsonify(url=_url(_reportar(clave, nota)))
    except psycopg.errors.UniqueViolation:
        db.rollback()
        return ya_enviado(clave) or (jsonify(error="Intenta de nuevo."), 500)
    except HayOtraCerca as e:
        db.rollback()
        return jsonify(error=str(e), cerca=True), 409
    except ValueError as e:
        db.rollback()
        return jsonify(error=str(e)), 400


# ---------------------------------------------------------------- coordinación
@bp.post("/<int:id>/estado")
@requiere("emergencias.gestionar")
def cambiar_estado(id):
    def hacer(e):
        nuevo = form_value("estado")
        if nuevo not in CAMBIOS[e["estado"]]:
            raise ValueError("La emergencia ya cambió de estado. Revisa cómo está ahora.")
        if nuevo in ("cerrada", "descartada", "duplicada"):
            soltados = _soltar_compromisos("n.emergencia_id", id)
            if soltados:
                anotar(id, f"Compromisos cancelados al cerrar: {len(soltados)}")
            avisar(f"Ya no hace falta que lleves ayuda: {_nombre(e)}.", _url(id) if nuevo == "cerrada" else url_for("emergencias.mapa"), soltados)
            avisar(f"{_nombre(e)}: {ESTADOS[nuevo][0].lower()}.", _url(id), {e["reportada_por"], e["lider_id"]} - set(soltados))
            if nuevo == "cerrada":
                avisar(f"Se cerró: {_nombre(e)}. Cuando te vayas, marca tu salida.", _url(id), _en_el_punto(id), incluir_actor=True)
            else:  # un reporte descartado ya no se puede abrir para marcar la salida
                get_db().execute("UPDATE presencias SET salida_en=now() WHERE emergencia_id=%s AND salida_en IS NULL", (id,))
        elif nuevo == "verificada":
            _avisar_respuesta(f"Emergencia: {_nombre(e)}. Gravedad {GRAVEDADES[e['gravedad']][0].lower()}.", e, [e["reportada_por"]])
        get_db().execute(
            """UPDATE emergencias SET estado=%(n)s, cerrada_en=CASE WHEN %(n)s='cerrada' THEN now() END,
                 verificada_en=CASE WHEN %(n)s='verificada' THEN now() ELSE verificada_en END WHERE id=%(id)s""", {"n": nuevo, "id": id}
        )
        anotar(id, f"Cambió el estado a «{ESTADOS[nuevo][0]}»", {"estado": e["estado"]}, {"estado": nuevo})
    return _accion(id, hacer, "Estado actualizado.")


@bp.post("/<int:id>/lider")
@requiere("emergencias.gestionar")
def nombrar_lider(id):
    def hacer(e):
        _exigir_abierta(e)
        u = get_db().execute(
            "SELECT id,nombre FROM usuarios WHERE id=%s AND activo AND rol = ANY(%s)",
            (form_value("lider", entero), list(PERMISOS["emergencias.responder"])),
        ).fetchone()
        if u is None:
            raise ValueError("Esa persona no puede ser líder: debe ser al menos voluntaria.")
        get_db().execute("UPDATE emergencias SET lider_id=%s, estado='en_atencion' WHERE id=%s", (u["id"], id))
        anotar(id, f"Nombró líder a {u['nombre']}", {"lider_id": e["lider_id"]}, {"lider_id": u["id"]})
        avisar(f"Eres líder de: {_nombre(e)}.", _url(id), [u["id"]])
    return _accion(id, hacer, "Líder asignado.")


@bp.post("/<int:id>/restringir")
@requiere("emergencias.gestionar")
def restringir(id):
    valor = request.form.get("valor") == "1"  # viaja el valor deseado: repetir el envío no lo invierte

    def hacer(e):
        get_db().execute("UPDATE emergencias SET restringida=%s WHERE id=%s", (valor, id))
        anotar(id, "Limitó el acceso a personal autorizado" if valor else "Abrió el acceso a voluntarios")
        if valor and not e["restringida"]:
            en_camino = get_db().execute(
                """SELECT DISTINCT u.id FROM compromisos c JOIN necesidades n ON n.id = c.necesidad_id JOIN usuarios u ON u.id = c.usuario_id
                   WHERE n.emergencia_id=%s AND c.estado IN ('comprometido','en_camino') AND u.rol='voluntario' AND u.id IS DISTINCT FROM %s""",
                (id, e["lider_id"]),
            ).fetchall()
            alli = [u for u in _en_el_punto(id, "voluntario") if u != e["lider_id"]]
            avisar(f"NO VAYAS: {_nombre(e)} es ahora solo para personal autorizado.", _url(id), [f["id"] for f in en_camino if f["id"] not in alli])
            avisar(f"{_nombre(e)} es ahora solo para personal autorizado. Sal con cuidado y marca tu salida.", _url(id), alli)
    return _accion(id, hacer, "Acceso actualizado.")


@bp.post("/<int:id>/ampliar")
@requiere("emergencias.gestionar")
def ampliar(id):
    def hacer(e):
        _exigir_abierta(e)
        if e["restringida"]:
            raise ValueError("Este punto es solo para personal autorizado.")
        if e["ampliada_en"]:
            raise ValueError("Ya se avisó a todos los voluntarios.")
        get_db().execute("UPDATE emergencias SET ampliada_en=now() WHERE id=%s", (id,))
        anotar(id, "Avisó a los voluntarios de todas las zonas")
        _avisar_lejanos(f"Se necesita más ayuda: {_nombre(e)}. ¿Puedes ir?", e)
    return _accion(id, hacer, "Se avisó a los voluntarios de todas las zonas.")


# ---------------------------------------------------------------- mi zona
@bp.route("/zona", methods=["GET", "POST"])
@requiere("emergencias.responder")
def zona():
    db = get_db()
    if request.method == "POST":
        try:
            lat = lng = km = None
            if request.form.get("km"):
                km = form_value("km", entero)
                if km not in DISTANCIAS:
                    raise ValueError("Elige una distancia de la lista.")
                # 3 decimales: unos 100 metros. Basta para avisar y no señala la casa de nadie.
                lat, lng = round(_coordenada("lat", -4.5, 13.6), 3), round(_coordenada("lng", -82, -66.8), 3)
            db.execute("UPDATE usuarios SET zona_lat=%s, zona_lng=%s, zona_km=%s WHERE id=%s", (lat, lng, km, current_user.id))
            db.commit()
            flash(f"Listo. Te avisaremos de las emergencias a menos de {km} km." if km else "Listo. Te avisaremos de todas las emergencias.", "ok")
            return redirect(url_for("avisos.lista"))
        except ValueError as e:
            flash(str(e).replace("dónde ocurre la emergencia", "el centro de tu zona"), "bad")
    fila = db.execute("SELECT zona_lat,zona_lng,zona_km FROM usuarios WHERE id=%s", (current_user.id,)).fetchone()
    return render_template("zona.html", zona=fila, distancias=DISTANCIAS)


# ---------------------------------------------------------------- quién está en el punto
def _en_el_punto(id, rol=None):
    filas = get_db().execute(
        """SELECT u.id FROM presencias p JOIN usuarios u ON u.id = p.usuario_id
           WHERE p.emergencia_id=%s AND p.salida_en IS NULL AND (%s::text IS NULL OR u.rol=%s)""", (id, rol, rol)
    ).fetchall()
    return [f["id"] for f in filas]


@bp.post("/<int:id>/llegue")
@requiere("emergencias.responder")
def llegue(id):
    def hacer(e):
        _exigir_abierta(e)
        if e["restringida"] and current_user.rol == "voluntario" and not _dirige(e):
            raise ValueError("Este punto es solo para personal autorizado. Aléjate del lugar.")
        db = get_db()
        db.execute("SELECT 1 FROM usuarios WHERE id=%s FOR UPDATE", (current_user.id,))  # ordena dos toques seguidos
        actual = mi_presencia()
        if actual and actual["emergencia_id"] == id:
            return
        if actual:
            db.execute("UPDATE presencias SET salida_en=now() WHERE id=%s", (actual["id"],))
            anotar(actual["emergencia_id"], "Salió del punto (llegó a otro)")
        db.execute("INSERT INTO presencias (emergencia_id,usuario_id) VALUES (%s,%s)", (id, current_user.id))
        anotar(id, "Llegó al punto")
    return _accion(id, hacer, "Llegada registrada. Cada hora te preguntaremos si estás bien.")


@bp.post("/<int:id>/bien")
@requiere("emergencias.responder")
def estoy_bien(id):
    def hacer(_e):
        hecho = get_db().execute(
            """UPDATE presencias SET visto_en=now(), recordado_en=NULL, alertado_en=NULL
               WHERE emergencia_id=%s AND usuario_id=%s AND salida_en IS NULL""", (id, current_user.id),
        )
        if not hecho.rowcount:
            raise ValueError("Primero marca que llegaste al punto.")
    return _accion(id, hacer, "Gracias por avisar.")


@bp.post("/<int:id>/sali")
@requiere("emergencias.responder")
def sali(id):
    def hacer(e):
        uid = form_value("usuario", entero) if request.form.get("usuario") else current_user.id
        if uid != current_user.id and not _dirige(e):
            abort(403)
        fila = get_db().execute(
            """UPDATE presencias p SET salida_en=now() FROM usuarios u
               WHERE u.id = p.usuario_id AND p.emergencia_id=%s AND p.usuario_id=%s AND p.salida_en IS NULL RETURNING u.nombre""", (id, uid),
        ).fetchone()
        if fila:
            anotar(id, "Salió del punto" if uid == current_user.id else f"Marcó la salida de {fila['nombre']}")
    return _accion(id, hacer, "Salida registrada. Gracias por tu ayuda.")


# ---------------------------------------------------------------- pedidos
@bp.post("/<int:id>/necesidades")
@requiere("emergencias.responder")
def pedir(id):
    def hacer(e):
        if not _dirige(e):
            abort(403)
        _exigir_abierta(e)
        clase = form_value("clase", opcion(["insumo", "personal"]))
        n = {
            "emergencia_id": id, "clase": clase, "nombre": form_value("nombre")[:80],
            "cantidad": form_value("cantidad", numero),
            "unidad": "personas" if clase == "personal" else form_value("unidad", opcion(UNIDADES)),
            "urgente": bool(request.form.get("urgente")),
        }
        if n["cantidad"] <= 0:
            raise ValueError("La cantidad debe ser mayor que cero.")
        if n["unidad"] not in ("kg", "L") and n["cantidad"] != int(n["cantidad"]):
            raise ValueError("La cantidad debe ser un número entero.")
        get_db().execute(
            """INSERT INTO necesidades (emergencia_id,clase,nombre,cantidad,unidad,urgente,creada_por)
               VALUES (%(emergencia_id)s,%(clase)s,%(nombre)s,%(cantidad)s,%(unidad)s,%(urgente)s,%(yo)s)""",
            n | {"yo": current_user.id},
        )
        anotar(id, f"Pidió {num(n['cantidad'])} {unid(n['unidad'], n['cantidad'])} de {n['nombre']}", despues=n)
        if n["urgente"]:
            _avisar_respuesta(f"Urgente: {num(n['cantidad'])} {unid(n['unidad'], n['cantidad'])} de {n['nombre']} para {_nombre(e)}.", e)
    return _accion(id, hacer, "Pedido publicado.")


@bp.post("/necesidades/<int:id>/cancelar")
@requiere("emergencias.responder")
def cancelar_pedido(id):
    def hacer(e):
        if not _dirige(e):
            abort(403)
        n = _necesidad_activa(id)
        avisar(f"Ya no hace falta {n['nombre']} en {_nombre(e)}.", _url(e["id"]), _soltar_compromisos("n.id", id))
        get_db().execute("UPDATE necesidades SET activa=FALSE WHERE id=%s", (id,))
        anotar(e["id"], f"Canceló el pedido de {n['nombre']}")
    return _accion(_de_necesidad(id), hacer, "Pedido cancelado.")


def _cantidad_pendiente(n):
    cantidad = form_value("cantidad", numero)
    if cantidad <= 0:
        raise ValueError("La cantidad debe ser mayor que cero.")
    if n["unidad"] not in ("kg", "L") and cantidad != int(cantidad):
        raise ValueError("La cantidad debe ser un número entero.")
    if cantidad > n["falta"]:
        raise ValueError(f"Solo faltan {num(n['falta'])} {unid(n['unidad'], n['falta'])} de {n['nombre']}." if n["falta"] else f"Ya está cubierto lo que se pidió de {n['nombre']}.")
    return cantidad


@bp.post("/necesidades/<int:id>/comprometer")
@requiere("emergencias.responder")
def comprometer(id):
    def hacer(e):
        _exigir_abierta(e)
        if e["restringida"] and current_user.rol == "voluntario" and not _dirige(e):
            raise ValueError("Este punto es solo para personal autorizado. No vayas al lugar.")
        n = _necesidad_activa(id)
        if get_db().execute(f"SELECT 1 FROM compromisos WHERE necesidad_id=%s AND usuario_id=%s AND movimiento_id IS NULL AND {VIVO}", (id, current_user.id)).fetchone():
            raise ValueError("Ya tienes un compromiso con este pedido. Cancélalo si quieres cambiar la cantidad.")
        cantidad = _cantidad_pendiente(n)
        get_db().execute("INSERT INTO compromisos (necesidad_id,usuario_id,cantidad) VALUES (%s,%s,%s)", (id, current_user.id, cantidad))
        anotar(e["id"], f"Se comprometió con {num(cantidad)} {unid(n['unidad'], cantidad)} de {n['nombre']}")
    return _accion(_de_necesidad(id), hacer, "¡Gracias! Avisa aquí cuando vayas en camino: si pasan 2 horas sin novedad, el compromiso vence.")


@bp.post("/necesidades/<int:id>/despachar")
@requiere("emergencias.despachar")
def despachar(id):
    def hacer(e):
        _exigir_abierta(e)
        n = _necesidad_activa(id)
        if n["clase"] != "insumo":
            raise ValueError("El personal no se despacha desde bodega.")
        cantidad = _cantidad_pendiente(n)
        lote = get_db().execute("SELECT * FROM donaciones WHERE id=%s", (form_value("lote", entero),)).fetchone()
        if lote is None or lote["unidad"] != n["unidad"]:
            raise ValueError("Ese producto no corresponde a lo que se pidió.")
        # Sale de inmediato; el líder confirma cuando llega. Los equipos salen como préstamo para que se devuelvan.
        mov = movimientos.registrar(
            "prestamo" if lote["tipo"] == "equipo" else "despacho", lote["id"], cantidad, -1,
            persona=f"Emergencia #{e['id']} · {e['referencia']}", motivo=f"Pedido de {n['nombre']}",
        )
        get_db().execute(
            "INSERT INTO compromisos (necesidad_id,usuario_id,cantidad,estado,movimiento_id) VALUES (%s,%s,%s,'en_camino',%s)",
            (id, current_user.id, cantidad, mov),
        )
        anotar(e["id"], f"Despachó {num(cantidad)} {lote['unidad']} de {lote['producto']} desde bodega")
        avisar(f"Bodega envió {num(cantidad)} {lote['unidad']} de {lote['producto']} a {_nombre(e)}.", _url(e["id"]), [e["lider_id"]])
    return _accion(_de_necesidad(id), hacer, "Despacho registrado y descontado de bodega. El líder confirmará cuando llegue.")


# ---------------------------------------------------------------- compromisos
def _compromiso(id):
    c = get_db().execute(
        f"SELECT *, ({VIVO}) AS vivo FROM compromisos WHERE id=%s", (id,)
    ).fetchone()
    if c["estado"] not in ("comprometido", "en_camino"):
        raise ValueError("Este compromiso ya se había resuelto.")
    return c


@bp.post("/compromisos/<int:id>/estado")
@requiere("emergencias.responder")
def mover_compromiso(id):
    def hacer(e):
        c = _compromiso(id)
        if c["usuario_id"] != current_user.id:
            abort(403)
        if c["movimiento_id"]:
            raise ValueError("Un despacho de bodega se cancela desde Movimientos.")
        nuevo = form_value("estado", opcion(["en_camino", "cancelado"]))
        n = get_db().execute(NECESIDADES + " WHERE n.id=%s", (c["necesidad_id"],)).fetchone()
        if nuevo == "en_camino":
            _exigir_abierta(e)
            if not n["activa"]:
                raise ValueError("Este pedido ya se canceló.")
            if e["restringida"] and current_user.rol == "voluntario" and not _dirige(e):
                raise ValueError("Este punto es solo para personal autorizado. No vayas al lugar.")
            if not c["vivo"] and c["cantidad"] > n["falta"]:
                raise ValueError("Tu compromiso venció y otra persona ya cubrió lo que faltaba.")
        get_db().execute("UPDATE compromisos SET estado=%s, actualizado_en=now() WHERE id=%s", (nuevo, id))
        anotar(e["id"], f"{'Va en camino con' if nuevo == 'en_camino' else 'Ya no puede llevar'} {num(c['cantidad'])} {unid(n['unidad'], c['cantidad'])} de {n['nombre']}")
    return _accion(_de_compromiso(id), hacer, "Actualizado.")


@bp.post("/compromisos/<int:id>/recibir")
@requiere("emergencias.responder")
def recibir(id):
    def hacer(e):
        if not _dirige(e):
            abort(403)
        _exigir_abierta(e)
        c = _compromiso(id)
        recibida = form_value("cantidad", numero)
        if not 0 < recibida <= c["cantidad"]:
            raise ValueError(f"La cantidad recibida debe estar entre 1 y {num(c['cantidad'])}. Si no llegó nada, cancélalo.")
        if c["movimiento_id"]:
            movimientos.confirmar_despacho(c["movimiento_id"])
        # El estado se comprueba de nuevo: bodega pudo cancelar el despacho en este instante.
        hecho = get_db().execute(
            """UPDATE compromisos SET estado='recibido', recibida=%s, recibido_por=%s, actualizado_en=now()
               WHERE id=%s AND estado IN ('comprometido','en_camino')""",
            (recibida, current_user.id, id),
        )
        if not hecho.rowcount:
            raise ValueError("Este compromiso ya se había resuelto.")
        n = get_db().execute("SELECT * FROM necesidades WHERE id=%s", (c["necesidad_id"],)).fetchone()
        nota = f" (faltaron {num(c['cantidad'] - recibida)})" if recibida < c["cantidad"] else ""
        anotar(e["id"], f"Recibió {num(recibida)} {unid(n['unidad'], recibida)} de {n['nombre']}{nota}")
    return _accion(_de_compromiso(id), hacer, "Recibido.")
