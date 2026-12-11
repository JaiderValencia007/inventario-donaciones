from io import BytesIO

import pytest

from test_avisos import textos
from test_emergencias import REP
from test_operacion import foto
from zonacero import fotos, identidad


@pytest.fixture(autouse=True)
def carpeta(tmp_path, monkeypatch):
    monkeypatch.setattr(fotos, "LOCAL", tmp_path)


def pedir(c, **cambio):
    datos = {k: foto() for k in identidad.FOTOS} | {"autorizo": "1"} | cambio
    return c.post("/voluntario", data=datos, content_type="multipart/form-data")


def archivos():
    return len(list(fotos.LOCAL.iterdir()))


def pendiente(sql):
    f = sql.execute("SELECT id FROM identificaciones WHERE resuelta_en IS NULL").fetchone()
    return f and f["id"]


@pytest.mark.parametrize("cambio", [{"autorizo": ""}, {"frente": ""}, {"reverso": ""}, {"selfie": ""}, {"selfie": b"no es foto"}])
def test_exige_las_tres_fotos_y_autorizacion(entrar, sql, cambio):
    if cambio.get("selfie"):
        cambio = {"selfie": (BytesIO(cambio["selfie"]), "x.jpg")}
    pedir(entrar("ciudadano"), **cambio)
    assert pendiente(sql) is None and archivos() == 0


def test_aprobar(entrar, usuarios, sql):
    c, adm = entrar("ciudadano"), entrar("admin")
    pedir(c)
    pedir(c)  # repetido
    id = pendiente(sql)
    assert archivos() == 3 and "quiere ser voluntario" in textos(sql, usuarios["admin"])[0]
    assert "en revisión" in c.get("/voluntario").text
    assert "Revisar solicitud" in adm.get("/admin/usuarios").text
    assert "1 persona quiere ser voluntaria" in adm.get("/").text
    assert adm.get(f"/admin/voluntarios/{id}").status_code == 200
    r = adm.get(f"/admin/voluntarios/{id}/frente")
    assert r.mimetype == "image/jpeg" and r.headers["Cache-Control"] == "no-store"
    r.close()  # en Windows no se puede borrar un archivo abierto
    adm.post(f"/admin/voluntarios/{id}", data={"decision": "aprobar"})
    u = sql.execute("SELECT * FROM usuarios WHERE id=%s", (usuarios["ciudadano"],)).fetchone()
    assert u["rol"] == "voluntario" and u["verificado_por"] == usuarios["admin"] and u["solicitud_voluntario_en"] is None
    assert archivos() == 0 and sql.execute("SELECT * FROM identificaciones").fetchall() == []
    assert adm.post(f"/admin/voluntarios/{id}", data={"decision": "aprobar"}).status_code == 404
    assert sql.execute("SELECT 1 FROM auditoria WHERE accion='ver fotos de identidad'").fetchone()


def test_rechazar_exige_motivo_y_se_puede_repetir(entrar, usuarios, sql):
    c, adm = entrar("ciudadano"), entrar("admin")
    pedir(c)
    id = pendiente(sql)
    adm.post(f"/admin/voluntarios/{id}", data={"decision": "rechazar", "motivo": " "})
    assert pendiente(sql) == id
    adm.post(f"/admin/voluntarios/{id}", data={"decision": "rechazar", "motivo": "borrosa"})
    assert archivos() == 0 and "borrosa" in textos(sql, usuarios["ciudadano"])[-1]
    assert sql.execute("SELECT rol FROM usuarios WHERE id=%s", (usuarios["ciudadano"],)).fetchone()["rol"] == "ciudadano"
    pedir(c)
    assert pendiente(sql)


def test_retirar_borra_las_fotos(entrar, sql):
    c = entrar("ciudadano")
    pedir(c)
    c.post("/voluntario/retirar")
    assert archivos() == 0 and pendiente(sql) is None


def test_si_falla_el_borrado_se_reintenta(app, entrar, sql, monkeypatch):
    pedir(entrar("ciudadano"))
    with monkeypatch.context() as m:
        m.setattr(fotos, "borrar", lambda r: False)
        entrar("admin").post(f"/admin/voluntarios/{pendiente(sql)}", data={"decision": "aprobar"})
    assert archivos() == 3 and sql.execute("SELECT resuelta_en FROM identificaciones").fetchone()["resuelta_en"]
    with app.app_context():
        identidad.limpiar()
    assert archivos() == 0 and sql.execute("SELECT * FROM identificaciones").fetchall() == []


def test_no_quedan_cedulas_si_falla_a_mitad(entrar, sql, monkeypatch):
    real, n = fotos.guardar, []

    def guardar(x):
        n.append(1)
        if len(n) == 3:
            raise ValueError("sin red")
        return real(x)
    monkeypatch.setattr(fotos, "guardar", guardar)
    pedir(entrar("ciudadano"))
    assert len(n) == 3 and archivos() == 0 and pendiente(sql) is None


def test_borrado_en_supabase(app, monkeypatch):
    llamadas = []
    monkeypatch.setattr(fotos, "_usa_supabase", lambda: True)
    monkeypatch.setattr(fotos, "_supabase", lambda ruta, datos, **k: llamadas.append((ruta, datos, k)))
    with app.app_context():
        assert fotos.borrar(["a.jpg"]) and fotos.borrar([])
    assert llamadas == [("object/evidencias", b'{"prefixes": ["a.jpg"]}', {"metodo": "DELETE"})]


def test_nadie_mas_ve_las_fotos(entrar, sql):
    pedir(entrar("ciudadano"))
    id = pendiente(sql)
    for rol in ("ciudadano", "voluntario", "bodega", "coordinador"):
        x = entrar(rol)
        assert x.get(f"/admin/voluntarios/{id}").status_code == 403
        assert x.get(f"/admin/voluntarios/{id}/selfie").status_code == 403
        assert x.post(f"/admin/voluntarios/{id}", data={"decision": "aprobar"}).status_code == 403


@pytest.mark.parametrize("rol", ["voluntario", "admin"])
def test_no_se_salta_la_verificacion(entrar, usuarios, sql, rol):
    entrar("admin").post(f"/admin/usuarios/{usuarios['ciudadano']}/rol", data={"rol": rol})
    assert sql.execute("SELECT rol FROM usuarios WHERE id=%s", (usuarios["ciudadano"],)).fetchone()["rol"] == "ciudadano"


def test_solo_voluntarios_en_adelante_reciben_emergencias(entrar, usuarios, sql):
    entrar("admin").post("/emergencias/nueva", data=REP)
    id = sql.execute("SELECT id FROM emergencias").fetchone()["id"]
    entrar("coordinador").post(f"/emergencias/{id}/estado", data={"estado": "verificada"})
    assert textos(sql, usuarios["ciudadano"]) == [] and len(textos(sql, usuarios["voluntario"])) == 1


def test_reporte_sin_descripcion(entrar, sql):
    entrar("ciudadano").post("/emergencias/nueva", data={**REP, "descripcion": ""})
    assert sql.execute("SELECT count(*) AS n FROM emergencias").fetchone()["n"] == 1


def test_cabeceras_y_sin_codigo_en_el_html(entrar):
    r = entrar("admin").get("/admin/usuarios")
    assert "script-src 'self';" in r.headers["Content-Security-Policy"]
    assert "onsubmit" not in r.text and "<script>" not in r.text


@pytest.mark.parametrize("url", ["/donaciones", "/admin/usuarios", "/familias"])
def test_el_menu_no_pisa_la_busqueda(entrar, url):
    assert 'name="q" value=""' in entrar("admin").get(url).text
    assert 'name="q" value="arroz"' in entrar("admin").get(url + "?q=arroz").text
