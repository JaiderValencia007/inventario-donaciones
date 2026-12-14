from concurrent.futures import ThreadPoolExecutor

import pytest

from test_operacion import estado as estado_mov, foto, stock, subir, ultimo
from zonacero.emergencias import metros

REP = {"tipo": "incendio", "gravedad": "alta", "descripcion": "Hay fuego", "referencia": "Calle 5", "lat": "3.4025", "lng": "-76.5486"}


def reportar(c, **k):
    return c.post("/emergencias/nueva", data=REP | k, content_type="multipart/form-data")


def emergencia(sql):
    return sql.execute("SELECT * FROM emergencias ORDER BY id DESC LIMIT 1").fetchone()


def pedir(c, id, nombre="Arroz", cantidad="5", **k):
    return c.post(f"/emergencias/{id}/necesidades", data={"clase": "insumo", "nombre": nombre, "cantidad": cantidad, "unidad": "kg"} | k)


def necesidad(sql):
    return sql.execute("SELECT id FROM necesidades ORDER BY id DESC LIMIT 1").fetchone()["id"]


def compromisos(sql):
    return sql.execute("SELECT * FROM compromisos ORDER BY id").fetchall()


@pytest.fixture()
def punto(entrar, usuarios, sql):
    """Emergencia verificada, con el voluntario de líder y un pedido de 5 kg de arroz."""
    reportar(entrar("ciudadano"))
    id = emergencia(sql)["id"]
    coord = entrar("coordinador")
    coord.post(f"/emergencias/{id}/estado", data={"estado": "verificada"})
    coord.post(f"/emergencias/{id}/lider", data={"lider": usuarios["voluntario"]})
    pedir(entrar("voluntario"), id)
    return {"id": id, "n": necesidad(sql)}


@pytest.fixture()
def otro(app, sql, usuarios):
    """Un segundo voluntario."""
    from conftest import CLAVE, HASH
    sql.execute("INSERT INTO usuarios (nombre,email,password_hash,rol) VALUES ('Otro','otro@x.co',%s,'voluntario')", (HASH,))
    c = app.test_client()
    c.post("/entrar", data={"email": "otro@x.co", "clave": CLAVE})
    return c


# ---------------------------------------------------------------- reportar
def test_metros():
    assert metros(3.4, -76.5, 3.4, -76.5) == 0
    assert 110_000 < metros(3, -76, 4, -76) < 112_000


@pytest.mark.parametrize("rol", ["ciudadano", "voluntario", "bodega", "coordinador", "admin"])
def test_cualquiera_reporta(entrar, sql, rol):
    assert reportar(entrar(rol), precision="12", afectados="3").status_code == 302
    e = emergencia(sql)
    assert (e["estado"], e["precision_m"], e["afectados"]) == ("reportada", 12, 3)
    assert "Sin verificar" in entrar("ciudadano").get("/emergencias").text


@pytest.mark.parametrize("malo", [
    {"lat": ""}, {"lat": "nan"}, {"lat": "0", "lng": "0"}, {"lat": "inf"}, {"lng": "abc"}, {"tipo": "x"}, {"gravedad": "x"},
    {"referencia": ""}, {"afectados": "-1"}, {"precision": "x"},
])
def test_reporte_invalido(entrar, sql, malo):
    assert reportar(entrar("ciudadano"), **malo).status_code == 200
    assert emergencia(sql) is None


def test_avisa_duplicado_cercano(entrar, sql):
    c = entrar("ciudadano")
    reportar(c)
    assert "Ya hay un reporte cerca" in reportar(c, lat="3.4030").text
    assert reportar(c, lat="3.4030", confirmo="1").status_code == 302
    assert reportar(c, lat="3.4200").status_code == 302
    assert sql.execute("SELECT count(*) n FROM emergencias").fetchone()["n"] == 3


def test_limite_de_reportes(entrar, sql):
    c = entrar("ciudadano")
    for _ in range(6):
        reportar(c, confirmo="1")
    assert sql.execute("SELECT count(*) n FROM emergencias").fetchone()["n"] == 5
    assert reportar(entrar("coordinador"), confirmo="1").status_code == 302


def test_foto_del_reporte(app, entrar, sql):
    reportar(entrar("ciudadano"), fotos=foto())
    id = emergencia(sql)["id"]
    assert entrar("voluntario").get(f"/emergencias/{id}/foto").mimetype == "image/jpeg"
    assert app.test_client().get(f"/emergencias/{id}/foto").status_code == 302
    reportar(entrar("ciudadano"), confirmo="1")
    assert entrar("voluntario").get(f"/emergencias/{id + 1}/foto").status_code == 404


def test_el_texto_no_se_ejecuta(entrar, sql):
    c = entrar("ciudadano")
    reportar(c, referencia='"><script>alert(1)</script>', descripcion="<img src=x onerror=1>")
    for url in ("/emergencias", "/emergencias/1", "/emergencias/nueva", "/emergencias/lista"):
        html = c.get(url).text
        assert "<script>alert" not in html and "<img src=x" not in html


# ---------------------------------------------------------------- estados
def test_verificar_y_cerrar_queda_en_el_historial(entrar, sql):
    reportar(entrar("ciudadano"))
    c, url = entrar("coordinador"), "/emergencias/1/estado"
    assert 'title="Por verificar"' in c.get("/emergencias").text
    c.post(url, data={"estado": "cerrada"})  # no se puede saltar la verificación
    assert emergencia(sql)["estado"] == "reportada"
    for nuevo in ("verificada", "en_atencion", "cerrada"):
        c.post(url, data={"estado": nuevo})
        assert emergencia(sql)["estado"] == nuevo
    assert emergencia(sql)["cerrada_en"]
    assert sql.execute("SELECT count(*) n FROM emergencia_historial").fetchone()["n"] == 4
    assert "Hay fuego" in c.get("/emergencias/1").text
    assert "Calle 5" in c.get("/emergencias?ver=cerradas").text and "Calle 5" not in c.get("/emergencias").text
    c.post(url, data={"estado": "en_atencion"})
    assert emergencia(sql)["cerrada_en"] is None


@pytest.mark.parametrize("rol", ["ciudadano", "voluntario", "bodega"])
def test_solo_coordinacion_verifica(entrar, sql, rol):
    reportar(entrar("ciudadano"))
    c = entrar(rol)
    for ruta in ("estado", "lider", "restringir"):
        assert c.post(f"/emergencias/1/{ruta}", data={"estado": "verificada"}).status_code == 403


def test_descartada_se_oculta(entrar, sql):
    reportar(entrar("ciudadano"))
    coord = entrar("coordinador")
    coord.post("/emergencias/1/estado", data={"estado": "descartada"})
    assert entrar("voluntario").get("/emergencias/1").status_code == 404
    assert entrar("voluntario").get("/emergencias/1/version").status_code == 404
    assert entrar("ciudadano").get("/emergencias/1").status_code == 200  # quien la reportó
    assert "Calle 5" in coord.get("/emergencias?ver=descartadas").text
    assert "Calle 5" not in entrar("voluntario").get("/emergencias?ver=descartadas").text


def test_lider_debe_ser_voluntario(entrar, usuarios, sql):
    reportar(entrar("ciudadano"))
    c = entrar("coordinador")
    c.post("/emergencias/1/lider", data={"lider": usuarios["voluntario"]})  # sin verificar
    c.post("/emergencias/1/estado", data={"estado": "verificada"})
    for malo in (usuarios["ciudadano"], 99999, "x"):
        c.post("/emergencias/1/lider", data={"lider": malo})
    assert emergencia(sql)["lider_id"] is None
    c.post("/emergencias/1/lider", data={"lider": usuarios["voluntario"]})
    assert emergencia(sql)["lider_id"] == usuarios["voluntario"] and emergencia(sql)["estado"] == "en_atencion"


# ---------------------------------------------------------------- pedidos
def test_el_lider_pide_solo_en_su_emergencia(entrar, punto, sql, otro):
    entrar("coordinador").post("/emergencias/nueva", data=REP | {"confirmo": "1"})
    entrar("coordinador").post("/emergencias/2/estado", data={"estado": "verificada"})
    lider = entrar("voluntario")
    assert pedir(lider, 2).status_code == 403
    assert pedir(otro, punto["id"]).status_code == 403
    assert pedir(entrar("bodega"), punto["id"]).status_code == 403
    assert pedir(entrar("ciudadano"), punto["id"]).status_code == 403
    assert otro.post(f"/emergencias/necesidades/{punto['n']}/cancelar").status_code == 403
    assert sql.execute("SELECT count(*) n FROM necesidades").fetchone()["n"] == 1
    pedir(lider, punto["id"], "Paramédicos", "2", clase="personal")
    assert sql.execute("SELECT unidad FROM necesidades ORDER BY id DESC LIMIT 1").fetchone()["unidad"] == "personas"


@pytest.mark.parametrize("malo", [{"cantidad": "0"}, {"cantidad": "-1"}, {"cantidad": "nan"}, {"unidad": "x"}, {"clase": "x"}, {"nombre": ""}, {"unidad": "und", "cantidad": "1.5"}])
def test_pedido_invalido(entrar, punto, sql, malo):
    pedir(entrar("voluntario"), punto["id"], **malo)
    assert sql.execute("SELECT count(*) n FROM necesidades").fetchone()["n"] == 1


def test_sin_verificar_no_acepta_ayuda(entrar, sql):
    reportar(entrar("ciudadano"))
    pedir(entrar("coordinador"), 1)
    assert sql.execute("SELECT count(*) n FROM necesidades").fetchone()["n"] == 0


# ---------------------------------------------------------------- compromisos
def test_comprometerse_y_recibir(entrar, punto, sql, otro):
    url = f"/emergencias/necesidades/{punto['n']}/comprometer"
    assert entrar("ciudadano").post(url, data={"cantidad": 1}).status_code == 403
    for malo in ("6", "0", "-1", "nan"):
        otro.post(url, data={"cantidad": malo})
    assert compromisos(sql) == []
    otro.post(url, data={"cantidad": "2"})
    otro.post(url, data={"cantidad": "1"})  # ya tiene uno
    assert len(compromisos(sql)) == 1
    html = otro.get(f"/emergencias/{punto['id']}").text
    assert all(t in html for t in ("Piden 5 kg", "en camino 2", "recibido 0", "Faltan 3"))
    c = compromisos(sql)[0]["id"]
    lider = entrar("voluntario")
    assert lider.post(f"/emergencias/compromisos/{c}/estado", data={"estado": "cancelado"}).status_code == 403
    assert otro.post(f"/emergencias/compromisos/{c}/recibir", data={"cantidad": "2"}).status_code == 403
    otro.post(f"/emergencias/compromisos/{c}/estado", data={"estado": "en_camino"})
    lider.post(f"/emergencias/compromisos/{c}/recibir", data={"cantidad": "3"})  # más de lo prometido
    assert compromisos(sql)[0]["estado"] == "en_camino"
    for _ in range(2):
        lider.post(f"/emergencias/compromisos/{c}/recibir", data={"cantidad": "1"})
    html = lider.get(f"/emergencias/{punto['id']}").text
    assert "en camino 0" in html and "recibido 1" in html
    otro.post(f"/emergencias/compromisos/{c}/estado", data={"estado": "cancelado"})
    assert compromisos(sql)[0]["estado"] == "recibido"


def test_compromiso_vence_a_las_dos_horas(entrar, punto, sql, otro):
    url = f"/emergencias/necesidades/{punto['n']}/comprometer"
    otro.post(url, data={"cantidad": "5"})
    c, bod = compromisos(sql)[0]["id"], entrar("bodega")
    bod.post(url, data={"cantidad": "1"})
    assert len(compromisos(sql)) == 1  # ya estaba cubierto
    sql.execute("UPDATE compromisos SET actualizado_en = now() - interval '121 minutes'")
    html = bod.get(f"/emergencias/{punto['id']}").text
    assert "Faltan 5" in html and "Venció" in html
    otro.post(f"/emergencias/compromisos/{c}/estado", data={"estado": "en_camino"})  # se reactiva: aún hace falta
    assert "Faltan" not in bod.get(f"/emergencias/{punto['id']}").text
    sql.execute("UPDATE compromisos SET actualizado_en = now() - interval '121 minutes', estado='comprometido'")
    bod.post(url, data={"cantidad": "1"})
    otro.post(f"/emergencias/compromisos/{c}/estado", data={"estado": "en_camino"})  # otro ya cubrió una parte
    assert compromisos(sql)[0]["estado"] == "comprometido"


def test_compromisos_simultaneos_no_exceden(entrar, punto, sql):
    clientes = [entrar(r) for r in ("voluntario", "bodega", "coordinador", "admin")]
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(lambda c: c.post(f"/emergencias/necesidades/{punto['n']}/comprometer", data={"cantidad": "2"}), clientes))
    assert len(compromisos(sql)) == 2


def test_punto_restringido(entrar, punto, sql, otro):
    url = f"/emergencias/necesidades/{punto['n']}/comprometer"
    otro.post(url, data={"cantidad": "1"})
    c = compromisos(sql)[0]["id"]
    for _ in range(2):
        entrar("coordinador").post(f"/emergencias/{punto['id']}/restringir", data={"valor": "1"})
    assert "Solo personal autorizado" in otro.get(f"/emergencias/{punto['id']}").text
    otro.post(f"/emergencias/compromisos/{c}/estado", data={"estado": "en_camino"})
    assert compromisos(sql)[0]["estado"] == "comprometido"
    otro.post(f"/emergencias/compromisos/{c}/estado", data={"estado": "cancelado"})
    otro.post(url, data={"cantidad": "1"})
    assert len(compromisos(sql)) == 1
    entrar("bodega").post(url, data={"cantidad": "1"})
    assert len(compromisos(sql)) == 2


def test_el_123_siempre_visible(entrar, punto):
    for url in ("/emergencias", "/emergencias/nueva", f"/emergencias/{punto['id']}"):
        assert "tel:123" in entrar("ciudadano").get(url).text


# ---------------------------------------------------------------- despachos de bodega
def despachar(c, punto, lote, cantidad):
    return c.post(f"/emergencias/necesidades/{punto['n']}/despachar", data={"lote": lote, "cantidad": cantidad})


def test_despacho_y_confirmacion_del_lider(entrar, datos, punto, sql, otro):
    bod, lider = entrar("bodega"), entrar("voluntario")
    for rol in ("voluntario", "coordinador", "ciudadano"):
        assert despachar(entrar(rol), punto, datos["arroz"], 1).status_code == 403
    for lote, cantidad in ((datos["arroz"], 6), (datos["vencido"], 1), (99999, 1), ("x", 1), (datos["arroz"], 0)):
        despachar(bod, punto, lote, cantidad)
    assert compromisos(sql) == [] and stock(sql, datos["arroz"]) == 10
    despachar(bod, punto, datos["arroz"], 4)
    c, m = compromisos(sql)[0], ultimo(sql)
    assert m["tipo"] == "despacho" and stock(sql, datos["arroz"]) == 6
    sql.execute("UPDATE compromisos SET actualizado_en = now() - interval '5 hours'")  # lo despachado no vence
    assert "en camino 4" in lider.get(f"/emergencias/{punto['id']}").text
    adm = entrar("admin")
    adm.post(f"/movimientos/{m['id']}/aprobar")  # se confirma en la emergencia, no aquí
    assert estado_mov(sql, m["id"]) == "pendiente"
    assert adm.get(f"/movimientos/{m['id']}").status_code == 200
    lider.post(f"/emergencias/compromisos/{c['id']}/recibir", data={"cantidad": "3"})
    assert estado_mov(sql, m["id"]) == "aprobado" and stock(sql, datos["arroz"]) == 6
    assert "faltaron 1" in lider.get(f"/emergencias/{punto['id']}").text


def test_quien_despacha_no_confirma(entrar, datos, punto, sql):
    adm = entrar("admin")
    despachar(adm, punto, datos["arroz"], 4)
    adm.post(f"/emergencias/compromisos/{compromisos(sql)[0]['id']}/recibir", data={"cantidad": "4"})
    assert compromisos(sql)[0]["estado"] == "en_camino" and estado_mov(sql, ultimo(sql)["id"]) == "pendiente"


def test_cancelar_despacho_devuelve_el_stock(entrar, datos, punto, sql):
    bod = entrar("bodega")
    despachar(bod, punto, datos["arroz"], 4)
    entrar("coordinador").post(f"/emergencias/{punto['id']}/estado", data={"estado": "cerrada"})
    assert emergencia(sql)["estado"] == "en_atencion"  # hay un despacho en camino
    c = compromisos(sql)[0]["id"]
    bod.post(f"/emergencias/compromisos/{c}/estado", data={"estado": "cancelado"})  # se hace desde Movimientos
    assert compromisos(sql)[0]["estado"] == "en_camino"
    bod.post(f"/movimientos/{ultimo(sql)['id']}/cancelar")
    assert stock(sql, datos["arroz"]) == 10 and compromisos(sql)[0]["estado"] == "cancelado"
    entrar("voluntario").post(f"/emergencias/compromisos/{c}/recibir", data={"cantidad": "4"})
    assert compromisos(sql)[0]["estado"] == "cancelado"
    entrar("coordinador").post(f"/emergencias/{punto['id']}/estado", data={"estado": "cerrada"})
    assert emergencia(sql)["estado"] == "cerrada"


def test_confirmar_y_cancelar_a_la_vez(entrar, datos, punto, sql):
    """Llega y se cancela en el mismo instante: gana uno solo y el stock siempre cuadra."""
    bod, lider = entrar("bodega"), entrar("voluntario")
    for _ in range(5):
        despachar(bod, punto, datos["arroz"], 1)
        c, m = compromisos(sql)[-1]["id"], ultimo(sql)["id"]
        with ThreadPoolExecutor(2) as ex:
            list(ex.map(lambda f: f(), [
                lambda: lider.post(f"/emergencias/compromisos/{c}/recibir", data={"cantidad": "1"}),
                lambda: bod.post(f"/movimientos/{m}/cancelar"),
            ]))
        assert (compromisos(sql)[-1]["estado"], estado_mov(sql, m)) in (("recibido", "aprobado"), ("cancelado", "cancelado"))


def test_camillas_salen_prestadas_y_vuelven(entrar, datos, punto, sql):
    bod, lider, adm = entrar("bodega"), entrar("voluntario"), entrar("admin")
    sql.execute("UPDATE donaciones SET unidad='und' WHERE id=%s", (datos["camilla"],))
    pedir(lider, punto["id"], "Camillas", "5", unidad="und")
    html = bod.get(f"/emergencias/{punto['id']}").text
    assert "hay 10 und" in html
    despachar(bod, {"n": necesidad(sql)}, datos["camilla"], 3)
    p = ultimo(sql)
    assert p["tipo"] == "prestamo" and stock(sql, datos["camilla"]) == 7
    lider.post(f"/emergencias/compromisos/{compromisos(sql)[0]['id']}/recibir", data={"cantidad": "3"})
    assert estado_mov(sql, p["id"]) == "aprobado"
    bod.post(f"/movimientos/{p['id']}/devolver", data={"tipo": "devolucion", "cantidad": "3"})
    dev = ultimo(sql)["id"]
    subir(bod, dev)
    adm.post(f"/movimientos/{dev}/aprobar")
    assert stock(sql, datos["camilla"]) == 10


# ---------------------------------------------------------------- cierre y privacidad
def test_cerrar_libera_compromisos(entrar, punto, sql, otro):
    otro.post(f"/emergencias/necesidades/{punto['n']}/comprometer", data={"cantidad": "1"})
    entrar("coordinador").post(f"/emergencias/{punto['id']}/estado", data={"estado": "cerrada"})
    assert compromisos(sql)[0]["estado"] == "cancelado"
    otro.post(f"/emergencias/necesidades/{punto['n']}/comprometer", data={"cantidad": "1"})
    assert len(compromisos(sql)) == 1
    assert "Resumen de la ayuda" in otro.get(f"/emergencias/{punto['id']}").text


def test_cancelar_pedido(entrar, punto, sql, otro):
    otro.post(f"/emergencias/necesidades/{punto['n']}/comprometer", data={"cantidad": "1"})
    entrar("voluntario").post(f"/emergencias/necesidades/{punto['n']}/cancelar")
    assert compromisos(sql)[0]["estado"] == "cancelado"
    otro.post(f"/emergencias/necesidades/{punto['n']}/comprometer", data={"cantidad": "1"})
    assert len(compromisos(sql)) == 1


def test_el_ciudadano_no_ve_datos_de_otros(entrar, punto, sql, otro):
    sql.execute("UPDATE usuarios SET telefono='3009998877'")
    otro.post(f"/emergencias/necesidades/{punto['n']}/comprometer", data={"cantidad": "1"})
    html = entrar("ciudadano").get(f"/emergencias/{punto['id']}").text
    assert "3009998877" not in html and "Otro" not in html and "en camino 1" in html
    assert "3009998877" in entrar("voluntario").get(f"/emergencias/{punto['id']}").text


def test_version_cambia_con_cada_novedad(entrar, punto, otro):
    antes = otro.get(f"/emergencias/{punto['id']}/version").text
    otro.post(f"/emergencias/necesidades/{punto['n']}/comprometer", data={"cantidad": "1"})
    assert otro.get(f"/emergencias/{punto['id']}/version").text != antes


def test_rutas_que_no_existen(entrar):
    c = entrar("admin")
    for url in ("/emergencias/999/estado", "/emergencias/999/necesidades", "/emergencias/necesidades/999/comprometer",
                "/emergencias/necesidades/999/despachar", "/emergencias/compromisos/999/recibir", "/emergencias/compromisos/999/estado"):
        assert c.post(url).status_code == 404, url


# ---------------------------------------------------------------- ajustes del barrido QA
def test_personal_en_singular(entrar, punto):
    lider = entrar("voluntario")
    pedir(lider, punto["id"], nombre="Paramédico", cantidad="1", clase="personal")
    html = lider.get(f"/emergencias/{punto['id']}").text
    assert "Piden 1 persona<" in html and "1 personas" not in html


def test_cerrar_avisa_y_deja_resumen(entrar, punto, sql, otro):
    otro.post(f"/emergencias/necesidades/{punto['n']}/comprometer", data={"cantidad": "1"})
    coord = entrar("coordinador")
    assert "1 persona tiene ayuda comprometida" in coord.get(f"/emergencias/{punto['id']}").text
    coord.post(f"/emergencias/{punto['id']}/estado", data={"estado": "cerrada"})
    html = coord.get(f"/emergencias/{punto['id']}").text
    assert "No llegó: 5" in html and "Faltan" not in html and "en camino" not in html.split("Resumen de la ayuda")[1].split("Dónde es")[0]
    assert "Compromisos cancelados al cerrar: 1" in html


def test_despacho_sin_lo_pedido_avisa(entrar, punto, datos):
    pedir(entrar("voluntario"), punto["id"], nombre="Vendas")
    html = entrar("bodega").get(f"/emergencias/{punto['id']}").text
    assert "En bodega no hay «Vendas»" in html and "Otros productos (reemplazo)" in html
    assert html.count("En bodega no hay") == 1  # el arroz sí está


def test_inventario_deja_lo_vencido_al_final(entrar, datos):
    html = entrar("bodega").get("/donaciones").text
    sep = html.index("No se pueden entregar")
    assert html.index("Arroz") < sep < html.index("Pan")
