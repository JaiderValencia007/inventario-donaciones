"""Donaciones ofrecidas desde la app: registrar → recoger con fotos → aprobar en el punto → suma al stock."""
import pytest

from test_operacion import foto

DON = {"producto": "Arroz", "categoria": "Granos y abarrotes", "cantidad": "10", "unidad": "kg", "vence": "2099-01-01",
       "modo": "recoger", "direccion": "Calle 5 # 62-10, Pampalinda", "telefono": "3001234567", "cuando": "Tardes"}


@pytest.fixture()
def recibiendo(sql, usuarios):
    sql.execute(
        "INSERT INTO punto_donacion (recibiendo,lugar,horario,telefono,no_llevar,actualizado_por) VALUES (TRUE,'Salón comunal','8 a 5','','',%s)",
        (usuarios["admin"],),
    )


def ofrecer(c, **k):
    return c.post("/donar/quiero", data=DON | k, content_type="multipart/form-data")


def oferta(sql):
    return sql.execute("SELECT * FROM ofrecidas ORDER BY id DESC LIMIT 1").fetchone()


def registrar(c, id, **k):
    datos = {"cantidad": "8", "categoria": "Granos y abarrotes", "vence": "2099-01-01", "fotos": foto()} | k
    return c.post(f"/recogidas/{id}/registrar", data=datos, content_type="multipart/form-data")


def lote(sql):
    return sql.execute("SELECT * FROM donaciones ORDER BY id DESC LIMIT 1").fetchone()


def avisos_de(sql, usuarios, rol):
    return [f["texto"] for f in sql.execute("SELECT texto FROM notificaciones WHERE usuario_id=%s ORDER BY id", (usuarios[rol],))]


def test_recorrido_completo_con_recogida(entrar, sql, usuarios, recibiendo):
    ciu, vol, bod = entrar("ciudadano"), entrar("voluntario"), entrar("bodega")
    ofrecer(ciu)
    o = oferta(sql)
    assert o["estado"] == "por_recoger" and o["donante_id"] == usuarios["ciudadano"]
    assert any("Donación para recoger: 10 kg de Arroz" in t for t in avisos_de(sql, usuarios, "voluntario"))
    assert "Calle 5 # 62-10" in vol.get("/recogidas").text

    vol.post(f"/recogidas/{o['id']}/tomar")
    assert oferta(sql)["estado"] == "asignada" and oferta(sql)["recoge_id"] == usuarios["voluntario"]
    assert any("voluntario recogerá tu donación" in t for t in avisos_de(sql, usuarios, "ciudadano"))

    registrar(vol, o["id"])
    o = oferta(sql)
    assert o["estado"] == "registrada" and o["direccion"] == "" and o["telefono"] == ""  # ya no hacen falta
    d = lote(sql)
    assert d["cantidad"] == 0 and d["donante"] == "ciudadano" and not d["activo"]  # pendiente: todavía no suma
    assert vol.post(f"/movimientos/{o['movimiento_id']}/aprobar").status_code == 403  # el voluntario no aprueba

    bod.post(f"/movimientos/{o['movimiento_id']}/aprobar")
    assert lote(sql)["cantidad"] == 8 and lote(sql)["activo"]  # suma la cantidad real recogida
    assert any("ya está en la bodega" in t for t in avisos_de(sql, usuarios, "ciudadano"))
    assert "Recibida en bodega" in ciu.get("/donar/mias").text


def test_el_donante_la_lleva(entrar, sql, usuarios, recibiendo):
    ciu = entrar("ciudadano")
    ofrecer(ciu, modo="llevar", direccion="", telefono="", cuando="")
    o = oferta(sql)
    assert o["estado"] == "por_recibir" and o["direccion"] == ""
    assert registrar(entrar("voluntario"), o["id"]).status_code == 302 and oferta(sql)["estado"] == "por_recibir"  # lo registra bodega
    registrar(entrar("bodega"), o["id"])
    o = oferta(sql)
    assert o["estado"] == "registrada"
    assert entrar("bodega").post(f"/movimientos/{o['movimiento_id']}/aprobar") and lote(sql)["cantidad"] == 0  # quien registró no aprueba
    entrar("admin").post(f"/movimientos/{o['movimiento_id']}/aprobar")
    assert lote(sql)["cantidad"] == 8


@pytest.mark.parametrize("malo", [
    {"direccion": ""}, {"telefono": "abc"}, {"cuando": ""}, {"cantidad": "0"}, {"cantidad": "-3"}, {"cantidad": "nan"},
    {"vence": "2020-01-01"}, {"categoria": "Otra"}, {"unidad": "toneladas"}, {"modo": "teletransportar"}, {"producto": ""},
])
def test_datos_invalidos(entrar, sql, recibiendo, malo):
    ofrecer(entrar("ciudadano"), **malo)
    assert oferta(sql) is None


def test_sin_punto_solo_se_pide_que_la_recojan(entrar, sql, usuarios):
    c = entrar("ciudadano")
    html = c.get("/donar/quiero").text
    assert "un voluntario pasa a recogerla" in html and "La llevo yo" not in html
    assert "Quiero donar" in c.get("/donar").text
    ofrecer(c, modo="llevar", direccion="", cuando="")
    assert oferta(sql) is None  # no hay punto a dónde llevarla
    ofrecer(c)
    assert oferta(sql)["estado"] == "por_recoger"


def test_limite_de_donaciones_en_curso(entrar, sql, recibiendo):
    c = entrar("ciudadano")
    for _ in range(6):
        ofrecer(c)
    assert sql.execute("SELECT count(*) AS n FROM ofrecidas").fetchone()["n"] == 5


def test_quien_no_debe_no_ve_ni_recoge(app, entrar, sql, usuarios, recibiendo):
    ofrecer(entrar("ciudadano"))
    o = oferta(sql)
    from conftest import HASH, CLAVE
    sql.execute("INSERT INTO usuarios (nombre,email,password_hash,rol) VALUES ('Otro','otro@x.co',%s,'ciudadano')", (HASH,))
    otro = app.test_client()
    otro.post("/entrar", data={"email": "otro@x.co", "clave": CLAVE})
    assert otro.get(f"/recogidas/{o['id']}").status_code == 404  # otro ciudadano no ve la dirección
    assert otro.post(f"/recogidas/{o['id']}/cancelar").status_code == 404
    assert otro.post(f"/recogidas/{o['id']}/tomar").status_code == 403
    assert otro.get("/recogidas").status_code == 403
    assert oferta(sql)["estado"] == "por_recoger"


def test_solo_quien_la_tomo_registra(entrar, sql, recibiendo):
    ofrecer(entrar("ciudadano"))
    o = oferta(sql)
    registrar(entrar("voluntario"), o["id"])  # sin tomarla
    assert oferta(sql)["estado"] == "por_recoger"
    entrar("voluntario").post(f"/recogidas/{o['id']}/tomar")
    entrar("coordinador").post(f"/recogidas/{o['id']}/tomar")  # ya la tiene otro
    assert oferta(sql)["recoge_id"] != None
    registrar(entrar("coordinador"), o["id"])
    assert oferta(sql)["estado"] == "asignada"


def test_nadie_recoge_su_propia_donacion(entrar, sql, recibiendo):
    vol = entrar("voluntario")
    ofrecer(vol)
    vol.post(f"/recogidas/{oferta(sql)['id']}/tomar")
    assert oferta(sql)["estado"] == "por_recoger"


def test_registrar_exige_foto_y_vencimiento(entrar, sql, recibiendo):
    ofrecer(entrar("ciudadano"))
    o, vol = oferta(sql), entrar("voluntario")
    vol.post(f"/recogidas/{o['id']}/tomar")
    vol.post(f"/recogidas/{o['id']}/registrar", data={"cantidad": "8", "categoria": "Granos y abarrotes", "vence": "2099-01-01"},
             content_type="multipart/form-data")
    registrar(vol, o["id"], vence="")
    registrar(vol, o["id"], vence="2020-01-01")
    assert oferta(sql)["estado"] == "asignada" and lote(sql) is None


def test_soltar_y_cancelar(entrar, sql, usuarios, recibiendo):
    ciu, vol, coo = entrar("ciudadano"), entrar("voluntario"), entrar("coordinador")
    ofrecer(ciu)
    o = oferta(sql)
    vol.post(f"/recogidas/{o['id']}/tomar")
    vol.post(f"/recogidas/{o['id']}/soltar")
    assert oferta(sql)["estado"] == "por_recoger" and oferta(sql)["recoge_id"] is None
    coo.post(f"/recogidas/{o['id']}/cancelar")  # sin motivo
    assert oferta(sql)["estado"] == "por_recoger"
    coo.post(f"/recogidas/{o['id']}/cancelar", data={"motivo": "Ya tenemos suficiente arroz"})
    o = oferta(sql)
    assert o["estado"] == "cancelada" and o["direccion"] == ""
    assert any("Ya tenemos suficiente arroz" in t for t in avisos_de(sql, usuarios, "ciudadano"))
    ofrecer(ciu)
    ciu.post(f"/recogidas/{oferta(sql)['id']}/cancelar")
    assert oferta(sql)["estado"] == "cancelada"


def test_rechazo_y_cancelacion_del_registro(entrar, sql, usuarios, recibiendo):
    ciu, vol, bod = entrar("ciudadano"), entrar("voluntario"), entrar("bodega")
    ofrecer(ciu)
    o = oferta(sql)
    vol.post(f"/recogidas/{o['id']}/tomar")
    registrar(vol, o["id"])
    vol.post(f"/movimientos/{oferta(sql)['movimiento_id']}/cancelar")  # se equivocó al registrar
    o = oferta(sql)
    assert o["estado"] == "asignada" and o["movimiento_id"] is None and o["recoge_id"] == usuarios["voluntario"]
    registrar(vol, o["id"])
    bod.post(f"/movimientos/{oferta(sql)['movimiento_id']}/rechazar", data={"motivo": "Estaba mojado"})
    assert "No se recibió" in ciu.get(f"/recogidas/{o['id']}").text
    assert any("Estaba mojado" in t for t in avisos_de(sql, usuarios, "ciudadano"))
    assert lote(sql)["cantidad"] == 0


def test_menu_y_paginas(entrar, sql, recibiendo):
    ciu = entrar("ciudadano")
    assert "Quiero donar" in ciu.get("/").text and "Quiero donar" in ciu.get("/donar").text
    ofrecer(ciu)
    assert "Pendiente de recoger" in ciu.get("/").text
    vol = entrar("voluntario")
    assert "1 donación por recoger" in vol.get("/").text
    html = vol.get(f"/recogidas/{oferta(sql)['id']}").text
    assert "Yo la recojo" in html and "3001234567" not in html  # el teléfono solo lo ve quien la toma
    vol.post(f"/recogidas/{oferta(sql)['id']}/tomar")
    assert "3001234567" in vol.get(f"/recogidas/{oferta(sql)['id']}").text
    assert entrar("bodega").get("/recogidas").status_code == 200


# ---------------------------------------------------------------- sin cuenta
SIN_CUENTA = {"nombre": "Marta Gómez", "acepto": "1"}


def test_donar_sin_cuenta(app, entrar, sql, usuarios, recibiendo):
    anon = app.test_client()
    assert "Tu nombre" in anon.get("/donar/quiero").text and "No necesitas cuenta" in anon.get("/donar").text
    r = anon.post("/donar/quiero", data=DON | SIN_CUENTA, content_type="multipart/form-data")
    o = oferta(sql)
    assert o["donante_id"] is None and o["donante_nombre"] == "Marta Gómez" and o["consentimiento"]
    assert o["donante_clave"] and "3001234567" not in o["donante_clave"]  # el número no se guarda legible en la clave
    assert r.location == f"/donar/seguir/{o['seguimiento']}"
    assert "Pendiente de recoger" in anon.get(r.location).text
    assert any("Donación para recoger" in t for t in avisos_de(sql, usuarios, "voluntario"))

    vol, bod = entrar("voluntario"), entrar("bodega")
    assert "Marta Gómez" in vol.get(f"/recogidas/{o['id']}").text
    vol.post(f"/recogidas/{o['id']}/tomar")
    registrar(vol, o["id"])
    bod.post(f"/movimientos/{oferta(sql)['movimiento_id']}/aprobar")
    assert lote(sql)["donante"] == "Marta Gómez" and lote(sql)["cantidad"] == 8
    o = oferta(sql)
    assert o["telefono"] == "" and o["direccion"] == "" and o["donante_clave"]  # el número se borra, el código queda
    assert "Recibida en bodega" in anon.get(f"/donar/seguir/{o['seguimiento']}").text


@pytest.mark.parametrize("malo", [{"nombre": ""}, {"acepto": ""}, {"telefono": ""}, {"telefono": "12"}])
def test_sin_cuenta_pide_nombre_telefono_y_autorizacion(app, sql, recibiendo, malo):
    app.test_client().post("/donar/quiero", data=DON | SIN_CUENTA | malo, content_type="multipart/form-data")
    assert oferta(sql) is None


def test_sin_cuenta_tambien_al_llevarla_pide_telefono(app, sql, recibiendo):
    anon = app.test_client()
    anon.post("/donar/quiero", data=DON | SIN_CUENTA | {"modo": "llevar", "direccion": "", "cuando": "", "telefono": ""}, content_type="multipart/form-data")
    assert oferta(sql) is None
    anon.post("/donar/quiero", data=DON | SIN_CUENTA | {"modo": "llevar", "direccion": "", "cuando": ""}, content_type="multipart/form-data")
    assert oferta(sql)["estado"] == "por_recibir" and oferta(sql)["telefono"] == "3001234567"


def test_sin_cuenta_limite_por_telefono(app, sql, recibiendo):
    for i in range(6):
        app.test_client().post("/donar/quiero", data=DON | SIN_CUENTA | {"telefono": "+57 300 123 4567" if i % 2 else "3001234567"},
                               content_type="multipart/form-data")
    assert sql.execute("SELECT count(*) AS n FROM ofrecidas").fetchone()["n"] == 5  # mismo teléfono escrito distinto


def test_enlace_de_seguimiento(app, sql, usuarios, recibiendo):
    anon = app.test_client()
    anon.post("/donar/quiero", data=DON | SIN_CUENTA, content_type="multipart/form-data")
    o = oferta(sql)
    assert app.test_client().get("/donar/seguir/no-existe").status_code == 404
    assert app.test_client().post("/donar/seguir/no-existe/cancelar").status_code == 404
    assert app.test_client().get(f"/recogidas/{o['id']}").status_code == 302  # sin cuenta no entra al detalle interno
    anon.post(f"/donar/seguir/{o['seguimiento']}/cancelar")
    o = oferta(sql)
    assert o["estado"] == "cancelada" and o["telefono"] == "" and o["direccion"] == ""
    assert "Cancelada" in anon.get(f"/donar/seguir/{o['seguimiento']}").text


def test_al_crear_cuenta_con_el_telefono_ve_su_historial(app, sql, usuarios, recibiendo):
    from test_acceso import REGISTRO
    anon = app.test_client()
    anon.post("/donar/quiero", data=DON | SIN_CUENTA | {"telefono": "300 123 4567"}, content_type="multipart/form-data")
    o = oferta(sql)
    anon.post("/registro", data=REGISTRO | {"teléfono": "+573001234567"})
    html = anon.get("/donar/mias").text
    assert "Arroz" in html and "Pendiente de recoger" in html
    detalle = anon.get(f"/recogidas/{o['id']}").text
    assert "Arroz" in detalle and "Calle 5" not in detalle and "3001234567" not in detalle  # no ve la dirección ni el teléfono
    assert anon.post(f"/recogidas/{o['id']}/cancelar").status_code == 403  # cancelar, solo con el enlace
    assert "Arroz" in anon.get("/").text

    otro = app.test_client()
    otro.post("/registro", data=REGISTRO | {"correo": "otro@y.co", "teléfono": "3109999999"})
    assert "Arroz" not in otro.get("/donar/mias").text
    assert otro.get(f"/recogidas/{o['id']}").status_code == 404


def test_voluntario_no_recoge_lo_que_dono_sin_cuenta(app, entrar, sql, usuarios, recibiendo):
    sql.execute("UPDATE usuarios SET telefono='3001234567' WHERE id=%s", (usuarios["voluntario"],))
    app.test_client().post("/donar/quiero", data=DON | SIN_CUENTA, content_type="multipart/form-data")
    vol = entrar("voluntario")
    vol.post(f"/recogidas/{oferta(sql)['id']}/tomar")
    assert oferta(sql)["estado"] == "por_recoger"
