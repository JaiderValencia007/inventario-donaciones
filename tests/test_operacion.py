from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import psycopg
import pytest
from PIL import Image

from zonacero import fotos
from zonacero.util import hoy, num

REC = {"producto": "Sal", "categoria": "Aseo", "tipo": "consumible", "cantidad": "2.5", "unidad": "kg", "donante": "X",
       "fecha_recepcion": "2026-01-01", "fecha_vencimiento": ""}
FAM = {"documento": "7654321", "sector": "Nápoles", "integrantes": "4", "prioridad": "Ninguna", "necesidad": "Aseo"}


def foto(formato="JPEG", tam=(40, 30), **k):
    b = BytesIO()
    Image.new("RGB", tam, "red").save(b, formato, **k)
    b.seek(0)
    return b, f"foto.{formato.lower()}"


def recibir(c, **k):
    return c.post("/donaciones/nueva", data=REC | {"fotos": foto()} | k, content_type="multipart/form-data")


def entregar(c, datos, cantidad, **k):
    return c.post("/movimientos/entrega", data={"documento": "1234567", "producto": datos["arroz"], "cantidad": cantidad,
                                               "fecha": str(hoy()), "responsable": "Yo"} | k)


def subir(c, id, f=None):
    return c.post(f"/movimientos/{id}/evidencias", data={"fotos": f or foto()}, content_type="multipart/form-data", follow_redirects=True)


def ultimo(sql):
    return sql.execute("SELECT * FROM movimientos ORDER BY id DESC LIMIT 1").fetchone()


def estado(sql, id):
    return sql.execute("SELECT estado FROM movimientos WHERE id=%s", (id,)).fetchone()["estado"]


def stock(sql, id):
    return sql.execute("SELECT cantidad FROM donaciones WHERE id=%s", (id,)).fetchone()["cantidad"]


@pytest.fixture(autouse=True)
def cuadre(sql):
    """Después de cada prueba, lo disponible debe coincidir exactamente con el historial."""
    yield
    assert sql.execute(
        """SELECT d.id, d.cantidad, h.total FROM donaciones d CROSS JOIN LATERAL (
               SELECT COALESCE(sum(CASE WHEN estado IN ('aprobado','anulado') THEN delta
                                        WHEN estado='pendiente' THEN least(delta,0) ELSE 0 END), 0) AS total
               FROM movimientos m WHERE m.donacion_id = d.id) h
           WHERE d.cantidad <> h.total"""
    ).fetchall() == []


def test_num():
    casos = {"55.000": "55", "2.500": "2.5", "100": "100", "0.000": "0", "1234567.000": "1234567"}
    assert {k: num(Decimal(k)) for k in casos} == casos


# ---------------------------------------------------------------- recepción y aprobación
def test_recepcion_suma_solo_al_aprobar(entrar, sql):
    vol, bod = entrar("voluntario"), entrar("bodega")
    assert recibir(vol).status_code == 302
    m = ultimo(sql)
    assert m["estado"] == "pendiente" and stock(sql, m["donacion_id"]) == 0
    assert "Sal" not in bod.get("/donaciones").text
    for _ in range(2):  # doble clic
        bod.post(f"/movimientos/{m['id']}/aprobar")
    assert stock(sql, m["donacion_id"]) == Decimal("2.5")
    assert "2.5 kg" in vol.get("/donaciones").text
    assert vol.get(f"/donaciones/{m['donacion_id']}").status_code == 200


def test_aprobaciones_simultaneas_suman_una_vez(entrar, sql):
    recibir(entrar("voluntario"))
    m = ultimo(sql)
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(lambda c: c.post(f"/movimientos/{m['id']}/aprobar"), [entrar("bodega"), entrar("admin"), entrar("bodega"), entrar("admin")]))
    assert stock(sql, m["donacion_id"]) == Decimal("2.5")


@pytest.mark.parametrize("rol", ["bodega", "admin"])
def test_nadie_resuelve_lo_propio(entrar, sql, usuarios, rol):
    c = entrar(rol)
    recibir(c)
    m = ultimo(sql)
    c.post(f"/movimientos/{m['id']}/aprobar")
    c.post(f"/movimientos/{m['id']}/rechazar", data={"motivo": "x"})
    assert estado(sql, m["id"]) == "pendiente"
    with pytest.raises(psycopg.errors.CheckViolation):  # ni siquiera escribiendo directo en la base
        sql.execute("UPDATE movimientos SET estado='aprobado', resuelto_por=registrado_por WHERE id=%s", (m["id"],))


@pytest.mark.parametrize("rol", ["voluntario", "coordinador", "ciudadano"])
def test_solo_bodega_y_admin_aprueban(entrar, sql, rol):
    recibir(entrar("bodega"))
    assert entrar(rol).post(f"/movimientos/{ultimo(sql)['id']}/aprobar").status_code == 403


def test_rechazar_exige_motivo(entrar, sql):
    recibir(entrar("voluntario"))
    m, bod = ultimo(sql), entrar("bodega")
    bod.post(f"/movimientos/{m['id']}/rechazar", data={"motivo": " "})
    assert estado(sql, m["id"]) == "pendiente"
    bod.post(f"/movimientos/{m['id']}/rechazar", data={"motivo": "no coincide"})
    assert estado(sql, m["id"]) == "rechazado" and stock(sql, m["donacion_id"]) == 0
    bod.post(f"/movimientos/{m['id']}/aprobar")
    assert stock(sql, m["donacion_id"]) == 0
    assert "no coincide" in entrar("voluntario").get(f"/movimientos/{m['id']}").text


def test_recepcion_invalida_no_guarda(entrar, sql):
    c = entrar("admin")
    malos = [{"cantidad": v} for v in ("NaN", "Infinity", "-1", "0", "abc", "1e30")]
    malos += [{"categoria": "X"}, {"fecha_vencimiento": "ayer"}, {"tipo": "x"}, {"categoria": "Panadería"}, {"fecha_recepcion": "2099-01-01"}]
    malos += [{"fotos": (BytesIO(b""), "")}, {"fotos": (BytesIO(b"no soy una foto"), "a.jpg")}, {"tipo": "equipo"}]
    for k in malos:
        assert recibir(c, **k).status_code == 200, k
    assert sql.execute("SELECT * FROM donaciones").fetchall() == []
    assert sql.execute("SELECT * FROM movimientos").fetchall() == []


# ---------------------------------------------------------------- fotos
def test_fotos_sin_gps_y_reducidas(app, entrar, sql):
    exif = Image.Exif()
    exif.get_ifd(0x8825)[1] = "N"
    exif[0x010E] = "dato-oculto"
    recibir(entrar("voluntario"), fotos=foto(tam=(4000, 1000), exif=exif))
    ruta = sql.execute("SELECT ruta FROM evidencias").fetchone()["ruta"]
    contenido = (Path(fotos.LOCAL) / ruta).read_bytes()
    img = Image.open(BytesIO(contenido))
    assert max(img.size) == 1600 and not img.getexif() and b"dato-oculto" not in contenido


@pytest.mark.parametrize("formato", ["PNG", "WEBP"])
def test_otros_formatos(entrar, sql, formato):
    recibir(entrar("voluntario"), fotos=foto(formato))
    assert sql.execute("SELECT count(*) n FROM evidencias").fetchone()["n"] == 1


def test_fotos_son_privadas(app, entrar, sql):
    recibir(entrar("bodega"))
    id = sql.execute("SELECT id FROM evidencias").fetchone()["id"]
    url = f"/movimientos/evidencias/{id}"
    r = entrar("coordinador").get(url)
    assert r.status_code == 200 and r.mimetype == "image/jpeg"
    assert entrar("voluntario").get(url).status_code == 403
    assert entrar("ciudadano").get(url).status_code == 403
    assert app.test_client().get(url).status_code == 302
    assert entrar("voluntario").get(f"/movimientos/{ultimo(sql)['id']}").status_code == 403


def test_maximo_de_fotos(entrar, sql):
    c = entrar("voluntario")
    c.post("/donaciones/nueva", data=REC | {"fotos": [foto() for _ in range(6)]}, content_type="multipart/form-data")
    assert ultimo(sql) is None
    c.post("/donaciones/nueva", data=REC | {"fotos": [foto() for _ in range(5)]}, content_type="multipart/form-data")
    assert "máximo" in subir(c, ultimo(sql)["id"]).text
    assert sql.execute("SELECT count(*) n FROM evidencias").fetchone()["n"] == 5


# ---------------------------------------------------------------- entregas
def test_entrega_reserva_foto_y_aprobacion(entrar, datos, sql):
    vol, bod = entrar("voluntario"), entrar("bodega")
    assert vol.get("/movimientos/entrega").status_code == 200
    assert "1234567" not in vol.get("/movimientos/entrega").text  # el voluntario no ve la lista de familias
    entregar(vol, datos, 4)
    id = ultimo(sql)["id"]
    assert stock(sql, datos["arroz"]) == 6
    bod.post(f"/movimientos/{id}/aprobar")
    assert estado(sql, id) == "pendiente"  # sin foto no hay aprobación
    subir(bod, id)  # la foto la sube quien registró
    bod.post(f"/movimientos/{id}/aprobar")
    assert estado(sql, id) == "pendiente"
    subir(vol, id)
    bod.post(f"/movimientos/{id}/aprobar")
    assert estado(sql, id) == "aprobado" and stock(sql, datos["arroz"]) == 6
    assert str(hoy()) in bod.get("/familias").text


def test_rechazar_o_cancelar_libera_la_reserva(entrar, datos, sql):
    vol, bod = entrar("voluntario"), entrar("bodega")
    entregar(vol, datos, 4)
    bod.post(f"/movimientos/{ultimo(sql)['id']}/rechazar", data={"motivo": "x"})
    assert stock(sql, datos["arroz"]) == 10
    entregar(vol, datos, 4)
    id = ultimo(sql)["id"]
    bod.post(f"/movimientos/{id}/cancelar")  # solo quien lo registró
    assert estado(sql, id) == "pendiente"
    for _ in range(2):
        vol.post(f"/movimientos/{id}/cancelar")
    assert estado(sql, id) == "cancelado" and stock(sql, datos["arroz"]) == 10


def test_entregas_invalidas(entrar, datos, sql):
    c = entrar("bodega")
    for malo in ("NaN", "0", "-1", "abc", "1e30", "10.001"):
        assert entregar(c, datos, malo).status_code == 200
    assert "está vencido" in entregar(c, datos, 1, producto=datos["vencido"]).text
    assert "se prestan" in entregar(c, datos, 1, producto=datos["camilla"]).text
    assert "No hay una familia" in entregar(c, datos, 1, documento="999999").text
    for k in ({"producto": "abc"}, {"producto": "99999"}, {"fecha": "2099-01-01"}, {"fecha": "0001-01-01"}):
        assert entregar(c, datos, 1, **k).status_code == 200
    assert sql.execute("SELECT count(*) n FROM movimientos WHERE tipo='entrega'").fetchone()["n"] == 0
    recibir(entrar("voluntario"))
    assert "no está aprobada" in entregar(c, datos, 1, producto=ultimo(sql)["donacion_id"]).text


def test_avisa_entrega_reciente(entrar, datos):
    c = entrar("bodega")
    entregar(c, datos, 1)
    r = entregar(c, datos, 1)
    assert "ya tiene una entrega" in c.get(r.location).text


def test_entregas_simultaneas_no_gastan_de_mas(entrar, datos, sql):
    clientes = [entrar("bodega") for _ in range(6)]
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda c: entregar(c, datos, 4), clientes))
    assert stock(sql, datos["arroz"]) == 2
    assert sql.execute("SELECT count(*) n FROM movimientos WHERE tipo='entrega'").fetchone()["n"] == 2


# ---------------------------------------------------------------- ajustes y anulaciones
def test_ajustes(entrar, datos, sql):
    bod, adm, id = entrar("bodega"), entrar("admin"), datos["arroz"]
    assert bod.get(f"/movimientos/ajuste/{id}").status_code == 200
    bod.post(f"/movimientos/ajuste/{id}", data={"sentido": "sumar", "cantidad": "5", "motivo": "conteo"})
    assert stock(sql, id) == 10
    adm.post(f"/movimientos/{ultimo(sql)['id']}/aprobar")
    assert stock(sql, id) == 15
    bod.post(f"/movimientos/ajuste/{id}", data={"sentido": "restar", "cantidad": "3", "motivo": "dañado"})
    assert stock(sql, id) == 12
    adm.post(f"/movimientos/{ultimo(sql)['id']}/aprobar")
    assert stock(sql, id) == 12
    bod.post(f"/movimientos/ajuste/{id}", data={"sentido": "restar", "cantidad": "13", "motivo": "x"})
    bod.post(f"/movimientos/ajuste/{id}", data={"sentido": "restar", "cantidad": "1", "motivo": ""})
    assert stock(sql, id) == 12


def test_editar_no_cambia_la_cantidad(entrar, datos, sql):
    c, id = entrar("bodega"), datos["arroz"]
    assert c.get(f"/donaciones/{id}/editar").status_code == 200
    c.post(f"/donaciones/{id}/editar", data=REC | {"producto": "Arroz blanco", "cantidad": "999", "unidad": "L"})
    d = sql.execute("SELECT * FROM donaciones WHERE id=%s", (id,)).fetchone()
    assert (d["producto"], d["cantidad"], d["unidad"]) == ("Arroz blanco", 10, "kg")
    assert c.get(f"/donaciones/{datos['camilla']}/editar").text.count("None") == 0


def test_anular_entrega_devuelve_el_stock(entrar, datos, sql):
    vol, bod, adm = entrar("voluntario"), entrar("bodega"), entrar("admin")
    entregar(vol, datos, 4)
    id = ultimo(sql)["id"]
    subir(vol, id)
    bod.post(f"/movimientos/{id}/aprobar")
    for _ in range(2):
        bod.post(f"/movimientos/{id}/anular", data={"motivo": "error"})
    assert sql.execute("SELECT count(*) n FROM movimientos WHERE tipo='anulacion'").fetchone()["n"] == 1
    anulacion = ultimo(sql)["id"]
    bod.post(f"/movimientos/{anulacion}/aprobar")  # la pidió bodega: no puede aprobarla
    assert stock(sql, datos["arroz"]) == 6
    adm.post(f"/movimientos/{anulacion}/aprobar")
    assert estado(sql, id) == "anulado" and stock(sql, datos["arroz"]) == 10
    assert adm.get(f"/movimientos/{id}").status_code == 200


def test_anular_recepcion(entrar, sql):
    vol, bod, adm = entrar("voluntario"), entrar("bodega"), entrar("admin")
    recibir(vol)
    m = ultimo(sql)
    bod.post(f"/movimientos/{m['id']}/aprobar")
    bod.post(f"/movimientos/{m['id']}/anular", data={"motivo": "duplicada"})
    adm.post(f"/movimientos/{ultimo(sql)['id']}/rechazar", data={"motivo": "sí llegó"})
    assert estado(sql, m["id"]) == "aprobado" and stock(sql, m["donacion_id"]) == Decimal("2.5")
    bod.post(f"/movimientos/{m['id']}/anular", data={"motivo": "duplicada"})
    adm.post(f"/movimientos/{ultimo(sql)['id']}/aprobar")
    assert estado(sql, m["id"]) == "anulado" and stock(sql, m["donacion_id"]) == 0
    assert "Sal" not in bod.get("/donaciones").text


# ---------------------------------------------------------------- préstamos
def test_prestamo_devolucion_y_perdida(entrar, datos, sql):
    bod, adm, id = entrar("bodega"), entrar("admin"), datos["camilla"]
    assert bod.get(f"/movimientos/prestamo/{id}").status_code == 200
    for malo in ("1.5", "11"):
        assert bod.post(f"/movimientos/prestamo/{id}", data={"cantidad": malo, "persona": "Ana"}).status_code == 200
    bod.post(f"/movimientos/prestamo/{datos['arroz']}", data={"cantidad": "1", "persona": "Ana"})
    assert stock(sql, datos["arroz"]) == 10
    bod.post(f"/movimientos/prestamo/{id}", data={"cantidad": "3", "persona": "Ana 300"})
    p = ultimo(sql)["id"]
    bod.post(f"/movimientos/{p}/devolver", data={"tipo": "devolucion", "cantidad": "1"})
    assert ultimo(sql)["id"] == p  # aún no está aprobado
    subir(bod, p)
    adm.post(f"/movimientos/{p}/aprobar")
    assert stock(sql, id) == 7 and "Faltan 3 por devolver" in adm.get("/movimientos?tipo=prestamo").text

    bod.post(f"/movimientos/{p}/devolver", data={"tipo": "devolucion", "cantidad": "4"})
    assert ultimo(sql)["id"] == p
    bod.post(f"/movimientos/{p}/devolver", data={"tipo": "devolucion", "cantidad": "2"})
    dev = ultimo(sql)["id"]
    bod.post(f"/movimientos/{p}/devolver", data={"tipo": "devolucion", "cantidad": "2"})
    bod.post(f"/movimientos/{p}/devolver", data={"tipo": "perdida", "cantidad": "1"})  # sin motivo
    bod.post(f"/movimientos/{p}/anular", data={"motivo": "x"})  # ya tiene devoluciones
    assert ultimo(sql)["id"] == dev
    adm.post(f"/movimientos/{dev}/aprobar")
    assert estado(sql, dev) == "pendiente"  # falta la foto
    subir(bod, dev)
    adm.post(f"/movimientos/{dev}/aprobar")
    assert stock(sql, id) == 9
    bod.post(f"/movimientos/{p}/devolver", data={"tipo": "perdida", "cantidad": "1", "motivo": "se rompió"})
    adm.post(f"/movimientos/{ultimo(sql)['id']}/aprobar")
    assert stock(sql, id) == 9 and "por devolver</span>" not in adm.get("/movimientos?tipo=prestamo").text
    assert adm.get(f"/movimientos/{p}").status_code == 200


# ---------------------------------------------------------------- listas y familias
def test_voluntario_solo_ve_lo_suyo(entrar, datos):
    entregar(entrar("bodega"), datos, 1)
    vol = entrar("voluntario")
    assert "1234567" not in vol.get("/movimientos").text
    assert "1234567" not in vol.post("/movimientos", data={"q": "1234"}).text
    assert "1234567" not in vol.get(f"/donaciones/{datos['arroz']}").text
    entregar(vol, datos, 1)
    assert "1234567" in vol.get("/movimientos").text


def test_listas_y_contador(entrar, datos, sql):
    entregar(entrar("voluntario"), datos, 1)
    bod = entrar("bodega")
    assert 'class="badge"' in bod.get("/movimientos").text
    for url in ("?estado=pendiente", "?tipo=entrega", "?tipo=x&estado=y"):
        assert bod.get("/movimientos" + url).status_code == 200
    assert "1234567" in bod.post("/movimientos?tipo=entrega", data={"q": "12345"}).text
    assert bod.get("/movimientos/99999").status_code == 404
    assert bod.get("/donaciones/99999").status_code == 404
    assert bod.get(f"/donaciones/{datos['arroz']}").status_code == 200
    assert sql.execute("SELECT count(*) n FROM auditoria WHERE entidad='movimiento'").fetchone()["n"] == 1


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


def test_familia_con_entregas_no_se_borra(entrar, datos, sql):
    entregar(entrar("bodega"), datos, 1)
    entrar("coordinador").post(f"/familias/{datos['familia']}/eliminar")
    assert sql.execute("SELECT count(*) n FROM familias").fetchone()["n"] == 1
