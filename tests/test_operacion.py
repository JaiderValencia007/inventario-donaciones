from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from zonacero.util import hoy, num

DON = {"producto": "Sal", "categoria": "Aseo", "cantidad": "2.5", "unidad": "kg", "donante": "X",
       "fecha_recepcion": "2026-01-01", "fecha_vencimiento": "2099-01-01"}
FAM = {"documento": "7654321", "sector": "Nápoles", "integrantes": "4", "prioridad": "Ninguna", "necesidad": "Aseo"}


def entrega(datos, cantidad, **k):
    return {"familia_id": datos["familia"], "donacion_id": datos["arroz"], "cantidad": cantidad,
            "fecha": str(hoy()), "responsable": "Yo"} | k


def stock(sql, datos):
    return sql.execute("SELECT cantidad FROM donaciones WHERE id=%s", (datos["arroz"],)).fetchone()["cantidad"]


def test_num():
    casos = {"55.000": "55", "2.500": "2.5", "100": "100", "0.000": "0", "1234567.000": "1234567"}
    assert {k: num(Decimal(k)) for k in casos} == casos


def test_donacion_completa_y_auditada(entrar, usuarios, sql):
    c = entrar("bodega")
    c.post("/donaciones/nueva", data=DON)
    assert "2.5 kg" in c.get("/donaciones").text
    c.post("/donaciones/1/editar", data=DON | {"producto": "Azúcar"})
    c.post("/donaciones/1/eliminar")
    a = sql.execute("SELECT usuario_id,accion,antes,despues FROM auditoria ORDER BY id").fetchall()
    assert [x["accion"] for x in a] == ["crear", "editar", "eliminar"]
    assert all(x["usuario_id"] == usuarios["bodega"] for x in a)
    assert (a[1]["antes"]["producto"], a[1]["despues"]["producto"]) == ("Sal", "Azúcar")
    assert entrar("admin").get("/admin/auditoria").status_code == 200


def test_valores_invalidos_no_rompen(entrar, datos, sql):
    c = entrar("admin")
    for malo in ("NaN", "Infinity", "-1", "abc", "1e30"):
        assert c.post("/donaciones/nueva", data=DON | {"cantidad": malo}).status_code == 200
        assert c.post("/entregas/nueva", data=entrega(datos, malo)).status_code == 200
    for k, v in {"categoria": "X", "fecha_vencimiento": "ayer"}.items():
        assert c.post("/donaciones/nueva", data=DON | {k: v}).status_code == 200
    assert c.post("/entregas/nueva", data=entrega(datos, 1, donacion_id="abc")).status_code == 200
    assert c.get("/donaciones/99999/editar").status_code == 404
    assert stock(sql, datos) == 10


def test_familias(entrar, sql):
    c = entrar("coordinador")
    c.post("/familias/nueva", data=FAM)
    assert "Ya existe una familia" in c.post("/familias/nueva", data=FAM).text
    c.post("/familias/1/editar", data=FAM | {"integrantes": "5"})
    assert sql.execute("SELECT integrantes FROM familias").fetchall() == [{"integrantes": 5}]
    html = c.post("/familias", data={"q": "7654"}).text
    assert "7654321" in html and "/familias/7654321" not in html
    assert c.get("/familias/1/editar").status_code == 200
    c.post("/familias/1/eliminar")
    assert sql.execute("SELECT * FROM familias").fetchall() == []


def test_entrega_descuenta_edita_y_devuelve(entrar, datos, sql):
    c = entrar("bodega")
    assert c.get("/entregas/nueva").status_code == 200
    c.post("/entregas/nueva", data=entrega(datos, 4))
    assert stock(sql, datos) == 6
    assert "4 kg" in c.get("/entregas").text
    assert c.get("/entregas/1/editar").status_code == 200
    c.post("/entregas/1/editar", data=entrega(datos, 10))
    assert stock(sql, datos) == 0
    c.post("/entregas/1/editar", data=entrega(datos, 11))
    assert stock(sql, datos) == 0
    c.post(f"/donaciones/{datos['arroz']}/eliminar")  # tiene entregas: no se puede
    assert stock(sql, datos) == 0
    c.post("/entregas/1/eliminar")
    c.post("/entregas/1/eliminar")
    assert stock(sql, datos) == 10


def test_no_se_entrega_vencido_ni_futuro(entrar, datos, sql):
    c = entrar("bodega")
    assert "está vencido" in c.post("/entregas/nueva", data=entrega(datos, 1, donacion_id=datos["vencido"])).text
    c.post("/entregas/nueva", data=entrega(datos, 1, fecha="2099-01-01"))
    assert sql.execute("SELECT * FROM entregas").fetchall() == []


def test_avisa_entrega_reciente(entrar, datos):
    c = entrar("bodega")
    c.post("/entregas/nueva", data=entrega(datos, 1))
    assert "ya había recibido" in c.post("/entregas/nueva", data=entrega(datos, 1), follow_redirects=True).text


def test_entregas_simultaneas_no_gastan_de_mas(entrar, datos, sql):
    clientes = [entrar("bodega") for _ in range(6)]
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda c: c.post("/entregas/nueva", data=entrega(datos, 4)), clientes))
    assert stock(sql, datos) == 2
    assert sql.execute("SELECT count(*) n FROM entregas").fetchone()["n"] == 2
