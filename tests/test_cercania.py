import time
import uuid

import pytest

from test_avisos import textos
from test_emergencias import REP, emergencia, otro, pedir, punto, reportar  # noqa: F401 (fixtures)
from zonacero import emergencias

CERCA, LEJOS = {"lat": "3.4100", "lng": "-76.5486"}, {"lat": "3.6000", "lng": "-76.5486"}  # a 0,8 km y a 22 km


def zona(c, **k):
    return c.post("/emergencias/zona", data={"km": "5"} | k)


def verificar(entrar, sql):
    reportar(entrar("ciudadano"))
    id = emergencia(sql)["id"]
    entrar("coordinador").post(f"/emergencias/{id}/estado", data={"estado": "verificada"})
    return id


@pytest.fixture()
def revisar(app):
    def _revisar():
        with app.test_request_context():
            emergencias.revisar_pendientes()
    return _revisar


def pasa(sql, minutos, tabla="emergencias", campo="verificada_en"):
    sql.execute(f"UPDATE {tabla} SET {campo} = {campo} - make_interval(mins => %s)", (minutos,))


# ---------------------------------------------------------------- cercanía
@pytest.mark.parametrize("lugar,recibe", [(CERCA, True), (LEJOS, False), ({"km": ""}, True)])
def test_solo_se_avisa_a_los_cercanos(entrar, usuarios, sql, lugar, recibe):
    assert zona(entrar("voluntario"), **lugar).status_code == 302
    verificar(entrar, sql)
    assert bool(textos(sql, usuarios["voluntario"])) == recibe
    assert textos(sql, usuarios["bodega"])  # bodega y coordinación se enteran siempre


def test_la_zona_se_guarda_aproximada_y_se_puede_quitar(entrar, usuarios, sql):
    c = entrar("voluntario")
    zona(c, lat="3.4567891", lng="-76.5432198")
    u = sql.execute("SELECT * FROM usuarios WHERE id=%s", (usuarios["voluntario"],)).fetchone()
    assert (u["zona_lat"], u["zona_lng"], u["zona_km"]) == (3.457, -76.543, 5)
    zona(c, km="")
    assert sql.execute("SELECT zona_km k FROM usuarios WHERE id=%s", (usuarios["voluntario"],)).fetchone()["k"] is None


@pytest.mark.parametrize("malo", [{"km": "999", **CERCA}, {"km": "x", **CERCA}, {"lat": "nan", "lng": "1"}, {}])
def test_zona_invalida(entrar, sql, malo):
    assert zona(entrar("voluntario"), **malo).status_code == 200
    assert sql.execute("SELECT count(*) n FROM usuarios WHERE zona_km IS NOT NULL").fetchone()["n"] == 0


def test_si_nadie_responde_se_avisa_a_los_lejanos_una_vez(entrar, usuarios, sql, revisar):
    vol = entrar("voluntario")
    zona(vol, **LEJOS)
    verificar(entrar, sql)
    revisar()
    assert textos(sql, usuarios["voluntario"]) == []  # todavía no pasan los 10 minutos
    pasa(sql, 11)
    revisar()
    revisar()
    assert len(textos(sql, usuarios["voluntario"])) == 1 and "Nadie ha respondido" in textos(sql, usuarios["voluntario"])[0]


def test_si_alguien_responde_no_se_molesta_a_los_lejanos(entrar, usuarios, sql, revisar, otro):  # noqa: F811
    zona(entrar("voluntario"), **LEJOS)
    id = verificar(entrar, sql)
    otro.post(f"/emergencias/{id}/llegue")
    pasa(sql, 11)
    revisar()
    assert textos(sql, usuarios["voluntario"]) == []


def test_restringida_no_se_amplia(entrar, usuarios, sql, revisar):
    zona(entrar("voluntario"), **LEJOS)
    id = verificar(entrar, sql)
    entrar("coordinador").post(f"/emergencias/{id}/restringir", data={"valor": "1"})
    pasa(sql, 11)
    revisar()
    entrar("coordinador").post(f"/emergencias/{id}/ampliar")
    assert textos(sql, usuarios["voluntario"]) == []


def test_avisar_a_todos_a_mano(entrar, usuarios, sql):
    zona(entrar("voluntario"), **LEJOS)
    id = verificar(entrar, sql)
    assert entrar("voluntario").post(f"/emergencias/{id}/ampliar").status_code == 403
    for _ in range(2):
        entrar("coordinador").post(f"/emergencias/{id}/ampliar")
    assert len(textos(sql, usuarios["voluntario"])) == 1


def test_pedido_urgente_respeta_la_zona(entrar, usuarios, sql):
    zona(entrar("voluntario"), **LEJOS)
    id = verificar(entrar, sql)
    coord = entrar("coordinador")
    pedir(coord, id, urgente="1")
    assert textos(sql, usuarios["voluntario"]) == [] and "Urgente" in textos(sql, usuarios["bodega"])[-1]
    coord.post(f"/emergencias/{id}/ampliar")
    pedir(coord, id, "Agua", urgente="1")
    assert "Agua" in textos(sql, usuarios["voluntario"])[-1]


# ---------------------------------------------------------------- llegada y salida
def presencias(sql):
    return sql.execute("SELECT * FROM presencias ORDER BY id").fetchall()


def test_llegar_estar_bien_y_salir(entrar, punto, sql, otro):  # noqa: F811
    url = f"/emergencias/{punto['id']}"
    otro.post(f"{url}/llegue")
    otro.post(f"{url}/llegue")
    assert len(presencias(sql)) == 1
    assert "Otro" in entrar("voluntario").get(url).text and "Estás en este punto" in otro.get("/").text
    pasa(sql, 70, "presencias", "visto_en")
    assert "Sin novedad" in entrar("coordinador").get(url).text
    otro.post(f"{url}/bien")
    assert "Sin novedad" not in entrar("coordinador").get(url).text
    otro.post(f"{url}/sali")
    assert presencias(sql)[0]["salida_en"] and "Estás en este punto" not in otro.get("/").text


def test_llegar_a_otro_punto_cierra_el_anterior(entrar, punto, sql, otro):  # noqa: F811
    reportar(entrar("ciudadano"), lat="3.5")
    id2 = emergencia(sql)["id"]
    entrar("coordinador").post(f"/emergencias/{id2}/estado", data={"estado": "verificada"})
    otro.post(f"/emergencias/{punto['id']}/llegue")
    otro.post(f"/emergencias/{id2}/llegue")
    a, b = presencias(sql)
    assert a["salida_en"] and not b["salida_en"] and b["emergencia_id"] == id2


def test_no_se_puede_llegar(entrar, punto, sql, otro):  # noqa: F811
    url = f"/emergencias/{punto['id']}"
    assert entrar("ciudadano").post(f"{url}/llegue").status_code == 403
    coord = entrar("coordinador")
    coord.post(f"{url}/restringir", data={"valor": "1"})
    otro.post(f"{url}/llegue")
    assert presencias(sql) == []
    entrar("voluntario").post(f"{url}/llegue")  # el líder sí
    assert len(presencias(sql)) == 1
    coord.post(f"{url}/restringir", data={"valor": "0"})
    coord.post(f"{url}/estado", data={"estado": "cerrada"})
    otro.post(f"{url}/llegue")
    assert len(presencias(sql)) == 1


def test_recordatorio_y_alerta(entrar, usuarios, punto, sql, otro, revisar):  # noqa: F811
    uid = sql.execute("SELECT id FROM usuarios WHERE email='otro@x.co'").fetchone()["id"]
    otro.post(f"/emergencias/{punto['id']}/llegue")
    pasa(sql, 61, "presencias", "visto_en")
    revisar()
    revisar()
    assert [t for t in textos(sql, uid) if "¿Estás bien?" in t] == [textos(sql, uid)[-1]]
    assert "Otro" not in " ".join(textos(sql, usuarios["coordinador"]))
    pasa(sql, 30, "presencias", "visto_en")
    revisar()
    revisar()
    for rol in ("coordinador", "voluntario"):  # coordinación y el líder
        assert len([t for t in textos(sql, usuarios[rol]) if "Otro no ha dicho" in t]) == 1
    otro.post(f"/emergencias/{punto['id']}/bien")
    p = presencias(sql)[0]
    assert p["recordado_en"] is None and p["alertado_en"] is None


def test_al_cerrar_se_pide_marcar_la_salida(entrar, punto, sql, otro):  # noqa: F811
    uid = sql.execute("SELECT id FROM usuarios WHERE email='otro@x.co'").fetchone()["id"]
    url = f"/emergencias/{punto['id']}"
    otro.post(f"{url}/llegue")
    entrar("coordinador").post(f"{url}/estado", data={"estado": "cerrada"})
    assert "marca tu salida" in textos(sql, uid)[-1] and presencias(sql)[0]["salida_en"] is None
    otro.post(f"{url}/sali")
    assert presencias(sql)[0]["salida_en"]


def test_al_restringir_se_pide_salir(entrar, punto, sql, otro):  # noqa: F811
    uid = sql.execute("SELECT id FROM usuarios WHERE email='otro@x.co'").fetchone()["id"]
    otro.post(f"/emergencias/{punto['id']}/llegue")
    entrar("coordinador").post(f"/emergencias/{punto['id']}/restringir", data={"valor": "1"})
    assert "Sal con cuidado" in textos(sql, uid)[-1]


def test_el_lider_marca_la_salida_de_otro(entrar, usuarios, punto, sql, otro):  # noqa: F811
    otro.post(f"/emergencias/{punto['id']}/llegue")
    entrar("voluntario").post(f"/emergencias/{punto['id']}/llegue")
    uid = sql.execute("SELECT id FROM usuarios WHERE email='otro@x.co'").fetchone()["id"]
    assert otro.post(f"/emergencias/{punto['id']}/sali", data={"usuario": usuarios["voluntario"]}).status_code == 403
    entrar("voluntario").post(f"/emergencias/{punto['id']}/sali", data={"usuario": uid})
    assert [bool(p["salida_en"]) for p in presencias(sql)] == [True, False]


# ---------------------------------------------------------------- reporte sin señal
def enviar(c, **k):
    return c.post("/emergencias/sin-senal", data=REP | {"clave": str(uuid.uuid4()), "escrito": str(int(time.time() * 1000))} | k)


def test_reenviar_no_duplica(entrar, sql):
    c, clave = entrar("ciudadano"), str(uuid.uuid4())
    a, b = enviar(c, clave=clave), enviar(c, clave=clave)
    assert a.status_code == b.status_code == 200 and a.json["url"] == b.json["url"]
    assert sql.execute("SELECT count(*) n FROM emergencias").fetchone()["n"] == 1
    assert "sin señal" in emergencia(sql)["descripcion"]


def test_cerca_de_otro_pide_confirmar(entrar, sql):
    c = entrar("ciudadano")
    enviar(c)
    r = enviar(c)
    assert r.status_code == 409 and r.json["cerca"]
    assert enviar(c, confirmo="1").status_code == 200


@pytest.mark.parametrize("malo", [{"lat": ""}, {"clave": "x"}, {"clave": ""}, {"tipo": "x"}])
def test_sin_senal_invalido(entrar, sql, malo):
    r = enviar(entrar("ciudadano"), **malo)
    assert r.status_code == 400 and r.json["error"] and emergencia(sql) is None


@pytest.mark.parametrize("escrito", ["", "x", "0", "99999999999999999999", "-1"])
def test_hora_rara_no_rompe(entrar, escrito):
    assert enviar(entrar("ciudadano"), escrito=escrito).status_code == 200


def test_la_clave_de_otro_no_sirve(entrar, sql):
    clave = str(uuid.uuid4())
    enviar(entrar("ciudadano"), clave=clave)
    r = enviar(entrar("bodega"), clave=clave, lat="3.5")
    assert r.status_code == 200 and sql.execute("SELECT count(*) n FROM emergencias").fetchone()["n"] == 2
