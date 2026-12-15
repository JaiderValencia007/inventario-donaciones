from datetime import timedelta

import pytest

from test_avisos import textos
from test_emergencias import otro, pedir, punto  # noqa: F401 (fixtures)
from test_operacion import REC, foto, recibir
from zonacero import emergencias, fotos
from zonacero.util import hoy

PUNTO = {"recibiendo": "1", "lugar": "Salón comunal", "horario": "8 a 5", "telefono": "300 123", "no_llevar": "Ropa rota\nVidrio"}


@pytest.fixture(autouse=True)
def carpeta(tmp_path, monkeypatch):
    monkeypatch.setattr(fotos, "LOCAL", tmp_path)


# ---------------------------------------------------------------- qué donar hoy
def test_pagina_publica(app, entrar, sql):
    anonimo = app.test_client()
    assert "no hay un punto donde llevar donaciones" in anonimo.get("/donar").text
    c = entrar("bodega")
    c.post("/donar/editar", data=PUNTO)
    c.post("/donar/lista", data={"producto": "Arroz", "nivel": "urgente"})
    c.post("/donar/lista", data={"producto": "ARROZ", "nivel": "suficiente"})
    c.post("/donar/lista", data={"producto": "<b>Agua", "nivel": "sirve"})
    t = anonimo.get("/donar").text
    assert "Salón comunal" in t and "Ropa rota" in t and "ya hay suficiente" in t and "&lt;b&gt;Agua" in t
    assert sql.execute("SELECT count(*) n FROM se_necesita").fetchone()["n"] == 2
    assert "Cambiar esta página" not in t
    c.post("/donar/editar", data=PUNTO | {"recibiendo": ""})
    assert "Salón comunal" not in anonimo.get("/donar").text


def test_cambiar_y_quitar(entrar, sql):
    c = entrar("coordinador")
    c.post("/donar/lista", data={"producto": "Agua", "nivel": "urgente"})
    id = sql.execute("SELECT id FROM se_necesita").fetchone()["id"]
    assert c.post(f"/donar/lista/{id}", data={"nivel": "x"}).status_code == 400
    c.post(f"/donar/lista/{id}", data={"nivel": "sirve"})
    assert sql.execute("SELECT nivel FROM se_necesita").fetchone()["nivel"] == "sirve"
    c.post(f"/donar/lista/{id}", data={"nivel": "quitar"})
    c.post(f"/donar/lista/{id}", data={"nivel": "quitar"})
    assert sql.execute("SELECT * FROM se_necesita").fetchall() == []


@pytest.mark.parametrize("malo", [{"lugar": ""}, {"horario": " "}])
def test_punto_incompleto_no_se_publica(entrar, sql, malo):
    entrar("bodega").post("/donar/editar", data=PUNTO | malo)
    assert sql.execute("SELECT * FROM punto_donacion").fetchall() == []


def test_lista_vieja(app, entrar, sql):
    c = entrar("bodega")
    c.post("/donar/editar", data=PUNTO)
    sql.execute("UPDATE punto_donacion SET actualizado_en = now() - interval '4 days'")
    assert "hace varios días" in app.test_client().get("/donar").text
    c.post("/donar/confirmar")
    assert "hace varios días" not in app.test_client().get("/donar").text


def test_sugerencias_no_se_publican_solas(app, entrar, punto, sql, datos):  # noqa: F811
    sql.execute("UPDATE donaciones SET cantidad=0 WHERE producto='Arroz'")
    sql.execute("INSERT INTO movimientos (donacion_id,tipo,cantidad,delta,estado,fecha) VALUES (%s,'ajuste',10,-10,'aprobado','2020-01-02')", (datos["arroz"],))
    c = entrar("coordinador")
    pedir(c, punto["id"], "Vendas raras")
    c.post("/donar/editar", data=PUNTO)
    t = c.get("/donar/editar").text
    assert "+ Arroz" in t and "+ Vendas raras" in t
    assert "Vendas raras" not in app.test_client().get("/donar").text


# ---------------------------------------------------------------- recepción corta
def test_recepcion_con_lo_minimo(entrar, sql):
    r = entrar("voluntario").post("/donaciones/nueva", data={"producto": "Jabón", "categoria": "Aseo", "cantidad": "3", "unidad": "und", "fotos": foto()},
                                  content_type="multipart/form-data")
    d = sql.execute("SELECT * FROM donaciones").fetchone()
    assert r.status_code == 302 and d["donante"] == "Anónimo" and d["tipo"] == "consumible" and d["fecha_recepcion"] == hoy()


@pytest.mark.parametrize("malo", [{"tipo": "x"}, {"categoria": ""}, {"categoria": "Panadería"}, {"fecha_recepcion": "x"}, {"cantidad": ""}])
def test_recepcion_invalida(entrar, sql, malo):
    assert recibir(entrar("voluntario"), **malo).status_code == 200
    assert sql.execute("SELECT * FROM donaciones").fetchall() == []


def test_si_falla_se_conserva_lo_escrito(entrar):
    t = entrar("voluntario").post("/donaciones/nueva", data=REC, content_type="multipart/form-data").text
    assert "Sube al menos una foto" in t and 'value="Sal"' in t


# ---------------------------------------------------------------- certificados
def subir(c, **k):
    return c.post("/certificados", data={"tipo": "Primeros auxilios", "entidad": "Cruz Roja", "vence": str(hoy() + timedelta(days=365)), "foto": foto()} | k,
                  content_type="multipart/form-data")


def cert(sql):
    return sql.execute("SELECT * FROM certificados ORDER BY id DESC LIMIT 1").fetchone()


def archivos():
    return len(list(fotos.LOCAL.iterdir()))


def test_aprobar_certificado(entrar, usuarios, punto, sql, otro):  # noqa: F811
    c, coord = entrar("voluntario"), entrar("coordinador")
    subir(c)
    id = cert(sql)["id"]
    assert archivos() == 1 and "certificado" in textos(sql, usuarios["coordinador"])[-1]
    assert "En revisión" in c.get("/certificados").text and "1 certificado por revisar" in coord.get("/").text
    url = f"/emergencias/{punto['id']}"
    c.post(f"{url}/llegue")
    assert '<span class="tag info">Primeros auxilios' not in coord.get(url).text
    r = coord.get(f"/certificados/{id}/foto")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    r.close()
    coord.post(f"/certificados/{id}", data={"decision": "aprobar"})
    assert archivos() == 0 and cert(sql)["foto"] is None and "aprobado" in textos(sql, usuarios["voluntario"])[-1]
    assert '<span class="tag info">Primeros auxilios' in otro.get(url).text
    sql.execute("UPDATE certificados SET vence = %s", (hoy() - timedelta(days=1),))
    assert '<span class="tag info">Primeros auxilios' not in otro.get(url).text and "Vencido" in c.get("/certificados").text
    assert coord.post(f"/certificados/{id}", data={"decision": "aprobar"}).status_code == 404


def test_rechazar_exige_motivo(entrar, usuarios, sql):
    subir(entrar("voluntario"))
    id, coord = cert(sql)["id"], entrar("coordinador")
    coord.post(f"/certificados/{id}", data={"decision": "rechazar"})
    assert cert(sql)["estado"] == "pendiente"
    coord.post(f"/certificados/{id}", data={"decision": "rechazar", "motivo": "borrosa"})
    assert cert(sql)["estado"] == "descartado" and archivos() == 0 and "borrosa" in textos(sql, usuarios["voluntario"])[-1]


def test_nadie_aprueba_su_certificado(entrar, sql):
    c = entrar("coordinador")
    subir(c)
    id = cert(sql)["id"]
    assert c.post(f"/certificados/{id}", data={"decision": "aprobar"}).status_code == 403
    assert c.get(f"/certificados/{id}/foto").status_code == 403 and "No hay certificados" in c.get("/certificados/revisar").text


def test_quitar_borra_la_foto_y_solo_el_dueno(entrar, sql):
    c = entrar("voluntario")
    subir(c)
    id = cert(sql)["id"]
    entrar("bodega").post(f"/certificados/{id}/quitar")
    assert cert(sql)["estado"] == "pendiente"
    c.post(f"/certificados/{id}/quitar")
    assert cert(sql)["estado"] == "descartado" and archivos() == 0


@pytest.mark.parametrize("malo", [{"tipo": "x"}, {"entidad": ""}, {"vence": ""}, {"vence": "2020-01-01"}, {"foto": ""}])
def test_certificado_invalido(entrar, sql, malo):
    subir(entrar("voluntario"), **malo)
    assert cert(sql) is None and archivos() == 0


def test_certificado_que_no_vence(entrar, sql):
    subir(entrar("voluntario"), vence="", no_vence="1")
    assert cert(sql)["vence"] is None


def test_avisos_de_vencimiento(app, entrar, usuarios, sql):
    subir(entrar("voluntario"), vence=str(hoy() + timedelta(days=20)))
    entrar("coordinador").post(f"/certificados/{cert(sql)['id']}", data={"decision": "aprobar"})

    def revisar():
        with app.test_request_context():
            emergencias.revisar_pendientes()
    antes = len(textos(sql, usuarios["voluntario"]))
    revisar()
    revisar()
    assert len(textos(sql, usuarios["voluntario"])) == antes + 1 and "vence:" in textos(sql, usuarios["voluntario"])[-1]
    sql.execute("UPDATE certificados SET vence = %s", (hoy() - timedelta(days=1),))
    revisar()
    revisar()
    assert len(textos(sql, usuarios["voluntario"])) == antes + 2 and "ya venció" in textos(sql, usuarios["voluntario"])[-1]
