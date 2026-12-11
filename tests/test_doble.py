import re
import time

import pytest

from conftest import CLAVE
from test_identidad import archivos, pedir
from zonacero import doble, fotos, util


@pytest.fixture(autouse=True)
def carpeta(tmp_path, monkeypatch):
    monkeypatch.setattr(fotos, "LOCAL", tmp_path)


@pytest.fixture()
def reloj(monkeypatch):
    """Un reloj que se adelanta a mano, para no esperar 30 segundos por cada código."""
    t = [time.time()]
    monkeypatch.setattr(doble.time, "time", lambda: t[0])
    return t


def codigo(secreto, reloj):
    return doble._totp(secreto).generate(reloj[0]).decode()


def activar(c, reloj):
    secreto = re.search(r'class="codigos">([A-Z2-7]+)<', c.get("/cuenta/doble").text)[1]
    html = c.post("/cuenta/doble", data={"codigo": codigo(secreto, reloj), "clave": CLAVE}).text
    reloj[0] += 60
    return secreto, re.findall(r"<li>([\w-]+)</li>", html)


def estado(sql, uid):
    return sql.execute("SELECT * FROM usuarios WHERE id=%s", (uid,)).fetchone()


def test_activar_y_entrar(app, entrar, usuarios, sql, reloj):
    c, otra = entrar("admin"), entrar("admin")
    secreto, recuperacion = activar(c, reloj)
    assert len(set(recuperacion)) == 8
    assert c.get("/cuenta").status_code == 200 and otra.get("/cuenta").status_code == 302  # cierra las otras sesiones
    guardado = estado(sql, usuarios["admin"])["totp_secreto"]
    assert guardado and secreto not in guardado
    assert secreto not in str(sql.execute("SELECT * FROM auditoria").fetchall())

    n = entrar("admin")  # solo la contraseña: no alcanza
    assert n.get("/admin/usuarios").location.startswith("/entrar")
    r = n.post("/entrar/codigo", data={"codigo": codigo(secreto, reloj)})
    assert r.location == "/" and n.get("/admin/usuarios").status_code == 200
    n2 = entrar("admin")  # el mismo código no sirve dos veces
    n2.post("/entrar/codigo", data={"codigo": codigo(secreto, reloj)})
    assert n2.get("/cuenta").status_code == 302


def test_codigo_de_recuperacion_una_sola_vez(entrar, reloj):
    _, recuperacion = activar(entrar("admin"), reloj)
    for bien in (True, False):
        c = entrar("admin")
        c.post("/entrar/codigo", data={"codigo": recuperacion[0].upper()})
        assert (c.get("/cuenta").status_code == 200) == bien


def test_bloqueo_por_codigos_malos(entrar, usuarios, sql, reloj):
    secreto, _ = activar(entrar("admin"), reloj)
    for _ in range(5):  # volver a escribir la contraseña no reinicia el conteo
        entrar("admin").post("/entrar/codigo", data={"codigo": "zzz"})
    assert estado(sql, usuarios["admin"])["bloqueado_hasta"]
    c = entrar("admin")
    c.post("/entrar/codigo", data={"codigo": codigo(secreto, reloj)})
    assert c.get("/cuenta").status_code == 302


def test_el_paso_intermedio_vence(entrar, reloj):
    secreto, _ = activar(entrar("admin"), reloj)
    c = entrar("admin")
    reloj[0] += 301
    c.post("/entrar/codigo", data={"codigo": codigo(secreto, reloj)})
    assert c.get("/cuenta").status_code == 302


@pytest.mark.parametrize("datos", [{"codigo": "000", "clave": CLAVE}, {"codigo": "ñ12345", "clave": CLAVE}, {"codigo": None, "clave": "mala"}])
def test_activar_exige_codigo_y_clave(entrar, usuarios, sql, reloj, datos):
    c = entrar("admin")
    secreto = re.search(r'class="codigos">([A-Z2-7]+)<', c.get("/cuenta/doble").text)[1]
    c.post("/cuenta/doble", data=datos | ({} if datos["codigo"] else {"codigo": codigo(secreto, reloj)}))
    assert estado(sql, usuarios["admin"])["totp_secreto"] is None


def test_obligatorio_para_administradores(app, entrar, reloj):
    app.config["DOBLE_OBLIGATORIO"] = True
    try:
        c = entrar("admin")
        for url in ("/", "/admin/usuarios", "/donaciones"):
            assert c.get(url).location == "/cuenta/doble"
        assert entrar("bodega").get("/").status_code == 200
        activar(c, reloj)
        assert c.get("/admin/usuarios").status_code == 200
    finally:
        app.config["DOBLE_OBLIGATORIO"] = False


def test_otro_admin_lo_quita(entrar, usuarios, sql, reloj):
    activar(entrar("bodega"), reloj)
    uid = usuarios["bodega"]
    activar(entrar("admin"), reloj)  # los códigos de uno no tocan al otro
    secreto_admin = estado(sql, usuarios["admin"])["totp_secreto"]
    sql.execute("UPDATE usuarios SET rol='admin', totp_secreto=NULL WHERE id=%s", (usuarios["coordinador"],))
    adm = entrar("coordinador")
    assert adm.post(f"/admin/usuarios/{usuarios['coordinador']}/doble").status_code == 403  # a sí mismo, no
    adm.post(f"/admin/usuarios/{uid}/doble")
    assert estado(sql, uid)["totp_secreto"] is None and entrar("bodega").get("/cuenta").status_code == 200
    assert estado(sql, usuarios["admin"])["totp_secreto"] == secreto_admin


def test_si_cambia_la_llave_sirven_los_de_recuperacion(app, entrar, reloj, monkeypatch):
    secreto, recuperacion = activar(entrar("admin"), reloj)
    from cryptography.fernet import Fernet
    monkeypatch.setattr(doble, "_cofre", lambda: Fernet(Fernet.generate_key()))
    c = entrar("admin")
    c.post("/entrar/codigo", data={"codigo": codigo(secreto, reloj)})
    assert c.get("/cuenta").status_code == 302
    c.post("/entrar/codigo", data={"codigo": recuperacion[1]})
    assert c.get("/cuenta").status_code == 200


# ---------------------------------------------------------------- verificación en persona
def test_verificar_en_persona(entrar, usuarios, sql):
    c, adm, uid = entrar("ciudadano"), entrar("admin"), usuarios["ciudadano"]
    c.post("/voluntario/persona")
    assert "en persona" in c.get("/voluntario").text and "1 persona quiere" in adm.get("/").text
    adm.post(f"/admin/usuarios/{uid}/en-persona")  # sin marcar que vio el documento
    assert estado(sql, uid)["rol"] == "ciudadano"
    adm.post(f"/admin/usuarios/{uid}/en-persona", data={"vi_documento": "1"})
    u = estado(sql, uid)
    assert u["rol"] == "voluntario" and u["verificado_por"] == usuarios["admin"] and u["solicitud_voluntario_en"] is None
    assert sql.execute("SELECT 1 FROM auditoria WHERE accion='verificar en persona'").fetchone()


def test_en_persona_borra_las_fotos_enviadas(entrar, usuarios):
    pedir(entrar("ciudadano"))
    assert archivos() == 3
    entrar("admin").post(f"/admin/usuarios/{usuarios['ciudadano']}/en-persona", data={"vi_documento": "1"})
    assert archivos() == 0


def test_descartar_y_retirar_en_persona(entrar, usuarios, sql):
    c, adm, uid = entrar("ciudadano"), entrar("admin"), usuarios["ciudadano"]
    c.post("/voluntario/persona")
    adm.post(f"/admin/usuarios/{uid}/descartar")
    assert estado(sql, uid)["solicitud_voluntario_en"] is None
    c.post("/voluntario/persona")
    c.post("/voluntario/retirar")
    assert estado(sql, uid)["solicitud_voluntario_en"] is None and estado(sql, uid)["rol"] == "ciudadano"


def test_en_persona_no_cambia_a_quien_ya_tiene_rol(entrar, usuarios, sql):
    entrar("admin").post(f"/admin/usuarios/{usuarios['bodega']}/en-persona", data={"vi_documento": "1"})
    assert estado(sql, usuarios["bodega"])["rol"] == "bodega"


# ---------------------------------------------------------------- fechas
def test_fechas_en_palabras():
    from datetime import date, timedelta
    h = util.hoy()
    assert [util.dia(h), util.dia(h - timedelta(days=1)), util.dia(h + timedelta(days=1))] == ["hoy", "ayer", "mañana"]
    assert util.dia(date(2020, 2, 1)) == "1 feb 2020" and util.dia(None) == "—"
