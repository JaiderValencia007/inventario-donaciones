import base64
import http.server
import os
import threading

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from pywebpush import WebPushException

from test_emergencias import REP, otro, pedir, punto, reportar  # noqa: F401 (fixtures)
from test_operacion import FAM, entregar, recibir, subir, ultimo
from zonacero import avisos

FCM = "https://fcm.googleapis.com/fcm/send/abc"
# conftest vacía «usuarios» en cascada: avisos y dispositivos también quedan limpios en cada prueba.


def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


LLAVES = {
    "p256dh": b64(ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)),
    "auth": b64(os.urandom(16)),
}


def suscribir(c, endpoint=FCM, **k):
    return c.post("/avisos/suscripcion", json={"endpoint": endpoint, "keys": LLAVES} | k)


def textos(sql, uid):
    return [f["texto"] for f in sql.execute("SELECT texto FROM notificaciones WHERE usuario_id=%s ORDER BY id", (uid,)).fetchall()]


@pytest.fixture()
def enviados(monkeypatch):
    lista = []
    monkeypatch.setattr(avisos, "webpush", lambda s, d, **k: lista.append((s["endpoint"], d, k)))
    return lista


# ---------------------------------------------------------------- dispositivos
def test_endpoints_permitidos():
    buenos = [FCM, "https://updates.push.services.mozilla.com/x", "https://web.push.apple.com/x", "https://wns2-x.notify.windows.com/w"]
    malos = ["http://fcm.googleapis.com/x", "https://malo.co", "https://fcm.googleapis.com.malo.co/x", "https://malo.co/fcm.googleapis.com",
             "https://fcm.googleapis.com@malo.co/", "https://a@fcm.googleapis.com/", "https://fcm.googleapis.com:8080/", "https://127.0.0.1/",
             "https://fcm.googleapis.com:x/", "https://[", "", None, 5, "https://xpush.apple.com", "https://fcm.googleapis.com/" + "a" * 1000]
    assert all(avisos._endpoint_valido(u) for u in buenos)
    assert not any(avisos._endpoint_valido(u) for u in malos)


@pytest.mark.parametrize("cuerpo", [None, [], "x", {}, {"endpoint": FCM}, {"endpoint": FCM, "keys": []}, {"endpoint": FCM, "keys": {"p256dh": 1, "auth": "x"}},
                                    {"endpoint": "https://malo.co", "keys": LLAVES}])
def test_suscripcion_invalida(entrar, sql, cuerpo):
    assert entrar("voluntario").post("/avisos/suscripcion", json=cuerpo).status_code == 400
    assert sql.execute("SELECT * FROM push_suscripciones").fetchall() == []


def test_el_dispositivo_sigue_a_la_sesion(entrar, usuarios, sql):
    dueno = lambda: [f["usuario_id"] for f in sql.execute("SELECT usuario_id FROM push_suscripciones").fetchall()]
    vol, bod = entrar("voluntario"), entrar("bodega")
    assert suscribir(vol).status_code == 204
    suscribir(vol)
    assert dueno() == [usuarios["voluntario"]]
    suscribir(bod)  # otra persona entra en el mismo celular
    assert dueno() == [usuarios["bodega"]]
    vol.post("/salir")  # no le quita los avisos a quien lo usa ahora
    assert dueno() == [usuarios["bodega"]]
    bod.post("/salir")
    assert dueno() == []


def test_desactivar_y_cambiar_clave_quitan_dispositivos(entrar, sql):
    from conftest import CLAVE
    c = entrar("voluntario")
    suscribir(c)
    c.post("/avisos/suscripcion/quitar")
    assert sql.execute("SELECT * FROM push_suscripciones").fetchall() == []
    suscribir(c)
    c.post("/cuenta/clave", data={"actual": CLAVE, "clave": "otra-clave-larga"})
    assert sql.execute("SELECT * FROM push_suscripciones").fetchall() == []


def test_maximo_de_dispositivos(entrar, sql):
    c = entrar("voluntario")
    for i in range(12):
        suscribir(c, FCM + str(i))
    assert sql.execute("SELECT count(*) n FROM push_suscripciones").fetchone()["n"] == 10


# ---------------------------------------------------------------- envío
def test_emergencia_verificada_avisa_a_todos(entrar, usuarios, sql, enviados):
    suscribir(entrar("voluntario"))
    suscribir(entrar("coordinador"), FCM + "2")
    reportar(entrar("ciudadano"))
    assert [e for e, *_ in enviados] == [FCM + "2"]  # sin verificar, solo coordinación
    assert textos(sql, usuarios["voluntario"]) == [] and len(textos(sql, usuarios["admin"])) == 1
    entrar("coordinador").post("/emergencias/1/estado", data={"estado": "verificada"})
    assert [e for e, *_ in enviados] == [FCM + "2", FCM]  # quien verificó no se avisa a sí mismo
    assert "Incendio en Calle 5" in enviados[-1][1] and '"/emergencias/1"' in enviados[-1][1]
    for rol in ("ciudadano", "voluntario", "bodega"):
        assert "Emergencia: Incendio" in textos(sql, usuarios[rol])[-1]


def test_si_se_deshace_no_hay_aviso(entrar, usuarios, sql, enviados):
    suscribir(entrar("coordinador"))
    reportar(entrar("ciudadano"), lat="50")
    assert enviados == [] and textos(sql, usuarios["coordinador"]) == []


def test_suspendido_no_recibe(entrar, usuarios, sql, enviados):
    suscribir(entrar("coordinador"))
    sql.execute("UPDATE usuarios SET activo=FALSE WHERE id=%s", (usuarios["coordinador"],))
    reportar(entrar("ciudadano"))
    assert enviados == []


@pytest.mark.parametrize("codigo,quedan", [(410, 0), (404, 0), (500, 1), (429, 1)])
def test_dispositivo_que_ya_no_existe_se_borra(entrar, sql, monkeypatch, codigo, quedan):
    class Resp:
        status_code = codigo

    def falla(*a, **k):
        raise WebPushException("x", response=Resp())
    monkeypatch.setattr(avisos, "webpush", falla)
    suscribir(entrar("coordinador"))
    assert reportar(entrar("ciudadano")).status_code == 302
    assert sql.execute("SELECT count(*) n FROM push_suscripciones").fetchone()["n"] == quedan


def test_si_el_servicio_falla_la_app_sigue(entrar, monkeypatch):
    def falla(*a, **k):
        raise ConnectionError
    monkeypatch.setattr(avisos, "webpush", falla)
    suscribir(entrar("coordinador"))
    assert reportar(entrar("ciudadano")).status_code == 302


def test_aviso_de_prueba(entrar, enviados):
    c = entrar("ciudadano")
    suscribir(c)
    c.post("/avisos/prueba")
    assert len(enviados) == 1


def test_envio_real_cifrado_y_firmado(app, entrar, sql):
    """Usa la librería de verdad contra un servidor local: el mensaje viaja cifrado y con firma."""
    recibido = {}

    class Servidor(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            recibido.update(self.headers.items(), cuerpo=self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(201)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Servidor)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    c = entrar("ciudadano")
    suscribir(c)
    sql.execute("UPDATE push_suscripciones SET endpoint=%s", (f"http://127.0.0.1:{srv.server_port}/x",))
    c.post("/avisos/prueba")
    srv.shutdown()
    srv.server_close()
    cab = {k.lower(): v for k, v in recibido.items()}
    assert cab["content-encoding"] == "aes128gcm" and cab["urgency"] == "high" and cab["ttl"] == "3600"
    assert cab["authorization"].lower().startswith("vapid ")
    with app.app_context():
        assert avisos.llave_publica() in cab["authorization"]
    assert b"funcionan" not in recibido["cuerpo"]


# ---------------------------------------------------------------- qué se avisa
def test_aprobaciones_y_rechazos(entrar, datos, usuarios, sql):
    vol, bod, uid = entrar("voluntario"), entrar("bodega"), usuarios["voluntario"]
    recibir(vol)
    bod.post(f"/movimientos/{ultimo(sql)['id']}/rechazar", data={"motivo": "no coincide"})
    assert "Recepción de Sal: rechazado. Motivo: no coincide" in textos(sql, uid)[-1]
    entregar(vol, datos, 1)
    id = ultimo(sql)["id"]
    subir(vol, id)
    bod.post(f"/movimientos/{id}/aprobar")
    assert "aprobado" in textos(sql, uid)[-1] and "1234567" not in "".join(textos(sql, uid))  # sin documentos de familias
    vol.post(f"/movimientos/{id}/cancelar")
    assert len(textos(sql, uid)) == 2


def test_cambio_de_rol(entrar, usuarios, sql):
    entrar("admin").post(f"/admin/usuarios/{usuarios['voluntario']}/rol", data={"rol": "bodega"})
    assert "bodega" in textos(sql, usuarios["voluntario"])[0]


def test_no_vayas_y_ya_no_hace_falta(entrar, usuarios, punto, sql, otro):  # noqa: F811
    uid = sql.execute("SELECT id FROM usuarios WHERE email='otro@x.co'").fetchone()["id"]
    otro.post(f"/emergencias/necesidades/{punto['n']}/comprometer", data={"cantidad": "1"})
    coord = entrar("coordinador")
    for _ in range(2):
        coord.post(f"/emergencias/{punto['id']}/restringir", data={"valor": "1"})
    assert [t for t in textos(sql, uid) if "NO VAYAS" in t] == [textos(sql, uid)[-1]]
    coord.post(f"/emergencias/{punto['id']}/estado", data={"estado": "cerrada"})
    assert "Ya no hace falta" in textos(sql, uid)[-1]
    assert "cerrada" in textos(sql, usuarios["ciudadano"])[-1]  # quien la reportó


def test_pedido_urgente_avisa_y_el_normal_no(entrar, usuarios, punto, sql):  # noqa: F811
    lider, uid = entrar("voluntario"), usuarios["bodega"]
    antes = len(textos(sql, uid))
    pedir(lider, punto["id"], "Agua", "3")
    assert len(textos(sql, uid)) == antes
    pedir(lider, punto["id"], "Suero", "3", urgente="1")
    assert "Urgente: 3 kg de Suero" in textos(sql, uid)[-1]


def test_lider_se_entera(entrar, usuarios, datos, punto, sql):  # noqa: F811
    assert any("Eres líder" in t for t in textos(sql, usuarios["voluntario"]))
    entrar("bodega").post(f"/emergencias/necesidades/{punto['n']}/despachar", data={"lote": datos["arroz"], "cantidad": 1})
    assert "Bodega envió 1 kg" in textos(sql, usuarios["voluntario"])[-1]


# ---------------------------------------------------------------- pantallas
def test_centro_de_avisos(entrar):
    entrar("ciudadano").post("/emergencias/nueva", data=REP)
    c = entrar("coordinador")
    assert 'title="Sin leer"' in c.get("/cuenta").text
    assert "Por verificar: Incendio" in c.get("/avisos").text
    assert 'title="Sin leer"' not in c.get("/cuenta").text
    assert "Por verificar: Incendio" not in entrar("voluntario").get("/avisos").text


def test_panel(entrar, datos, punto, sql):  # noqa: F811
    entrar("voluntario").post(f"/emergencias/necesidades/{punto['n']}/comprometer", data={"cantidad": "2"})
    html = entrar("voluntario").get("/").text
    assert "Incendio" in html and "2 kg" in html and "Vencido" in html
    assert "Solo vencido" in html  # el pan vencido no cuenta como disponible, y se dice por qué
    assert "Equipos prestados" not in html
    bod = entrar("bodega")
    bod.post(f"/movimientos/prestamo/{datos['camilla']}", data={"cantidad": "3", "persona": "Ana"})
    p = ultimo(sql)["id"]
    subir(bod, p)
    adm = entrar("admin")
    assert "1 registro por aprobar" in adm.get("/").text
    adm.post(f"/movimientos/{p}/aprobar")
    assert "3 Camilla" in adm.get("/").text
    r = entrar("ciudadano").get("/")
    assert r.status_code == 200 and "Quiero ayudar" in r.text and "Entregar ayuda" not in r.text


def test_panel_vacio(entrar):
    assert entrar("admin").get("/").status_code == 200


def test_sw_y_manifest(app, sql):
    c = app.test_client()
    r = c.get("/sw.js")
    assert r.mimetype == "text/javascript" and r.headers["Cache-Control"] == "no-cache"
    m = c.get("/static/manifest.webmanifest")
    assert m.mimetype == "application/manifest+json"
    for i in m.get_json(force=True)["icons"]:
        assert c.get(i["src"]).status_code == 200


def test_familia_exige_autorizacion(entrar, sql):
    c = entrar("coordinador")
    c.post("/familias/nueva", data={k: v for k, v in FAM.items() if k != "autorizo"})
    assert sql.execute("SELECT * FROM familias").fetchall() == []
    c.post("/familias/nueva", data=FAM)
    assert sql.execute("SELECT autorizacion_en a FROM familias").fetchone()["a"]
    assert "Falta autorización" not in c.get("/familias").text


def test_politica_de_datos(app):
    c = app.test_client()
    assert "Borrador" in c.get("/privacidad").text
    app.config.update(RESPONSABLE_DATOS="Fundación X", CONTACTO_DATOS="datos@x.co")
    try:
        html = c.get("/privacidad").text
        assert "Fundación X" in html and "Borrador" not in html
    finally:
        app.config.update(RESPONSABLE_DATOS="", CONTACTO_DATOS="")
