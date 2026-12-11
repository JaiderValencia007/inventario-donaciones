import re

import pytest

from conftest import CLAVE
from zonacero.permisos import PERMISOS, ROLES

REGISTRO = {"nombre": "Ana", "correo": "Ana@X.co", "teléfono": "3001234567", "clave": CLAVE, "clave2": CLAVE, "acepto": "1"}

# Escrita a mano a propósito: si alguien cambia PERMISOS por error, esto falla.
ESPERADO = {
    "/avisos": {"ciudadano", "voluntario", "bodega", "coordinador", "admin"},
    "/cuenta": {"ciudadano", "voluntario", "bodega", "coordinador", "admin"},
    "/emergencias": {"ciudadano", "voluntario", "bodega", "coordinador", "admin"},
    "/emergencias/nueva": {"ciudadano", "voluntario", "bodega", "coordinador", "admin"},
    "/donaciones": {"voluntario", "bodega", "coordinador", "admin"},
    "/donaciones/nueva": {"voluntario", "bodega", "coordinador", "admin"},
    "/movimientos": {"voluntario", "bodega", "coordinador", "admin"},
    "/movimientos/entrega": {"voluntario", "bodega", "coordinador", "admin"},
    "/familias": {"bodega", "coordinador", "admin"},
    "/familias/nueva": {"coordinador", "admin"},
    "/admin/usuarios": {"admin"},
    "/admin/auditoria": {"admin"},
}


def rutas_privadas(app):
    for regla in app.url_map.iter_rules():
        vista = app.view_functions[regla.endpoint]
        if regla.endpoint != "static" and not getattr(vista, "publico", False):
            for metodo in regla.methods - {"HEAD", "OPTIONS"}:
                yield vista, metodo, re.sub(r"<[^>]+>", "1", regla.rule)


@pytest.mark.parametrize("rol", ROLES)
def test_paginas_por_rol(entrar, rol):
    c = entrar(rol)
    for url, roles in ESPERADO.items():
        assert c.get(url).status_code == (200 if rol in roles else 403), (rol, url)


@pytest.mark.parametrize("rol", ROLES)
def test_todas_las_rutas_respetan_permisos(app, entrar, rol):
    c = entrar(rol)
    for vista, metodo, url in rutas_privadas(app):
        assert hasattr(vista, "permiso"), f"{url} no tiene permiso declarado"
        if rol not in PERMISOS[vista.permiso]:
            assert c.open(url, method=metodo).status_code == 403, (rol, metodo, url)


def test_sin_sesion_todo_lleva_al_login(app, sql):
    c = app.test_client()
    for _, metodo, url in rutas_privadas(app):
        r = c.open(url, method=metodo)
        assert r.status_code == 302 and r.location.startswith("/entrar"), (metodo, url)


def test_publicas(app, sql):
    c = app.test_client()
    for url in ("/entrar", "/registro", "/privacidad", "/healthz", "/static/style.css", "/sw.js", "/static/manifest.webmanifest", "/static/sin-conexion.html"):
        assert c.get(url).status_code == 200, url


def test_csrf_activo(app, sql):
    app.config["WTF_CSRF_ENABLED"] = True
    try:
        assert app.test_client().post("/entrar", data={}).status_code == 400
    finally:
        app.config["WTF_CSRF_ENABLED"] = False


@pytest.mark.parametrize("destino", ["https://malo.co", "//malo.co", "/\\malo.co", "/\t/malo.co"])
def test_login_no_redirige_afuera(app, usuarios, destino):
    r = app.test_client().post("/entrar", query_string={"next": destino}, data={"email": "admin@x.co", "clave": CLAVE})
    assert r.location == "/"


def test_login_vuelve_a_la_pagina(app, usuarios):
    r = app.test_client().post("/entrar?next=/familias", data={"email": "admin@x.co", "clave": CLAVE})
    assert r.location == "/familias"


def test_bloqueo_tras_cinco_fallos(entrar, sql):
    for _ in range(4):
        entrar("admin", "mala")
    assert entrar("admin").get("/cuenta").status_code == 200  # 4 no bloquean, y entrar reinicia el conteo
    for _ in range(5):
        entrar("admin", "mala")
    assert entrar("admin").get("/cuenta").status_code == 302
    sql.execute("UPDATE usuarios SET bloqueado_hasta = now() - interval '1 second'")
    assert entrar("admin").get("/cuenta").status_code == 200


def test_registro(app, sql):
    c = app.test_client()
    c.post("/registro", data=REGISTRO | {"rol": "admin", "voluntario": "1"})
    u = sql.execute("SELECT * FROM usuarios").fetchone()
    assert (u["email"], u["rol"]) == ("ana@x.co", "ciudadano")
    assert u["consentimiento_en"] and u["solicitud_voluntario_en"]
    assert c.get("/cuenta").status_code == 200
    app.test_client().post("/registro", data=REGISTRO)  # duplicado
    assert sql.execute("SELECT count(*) n FROM usuarios").fetchone()["n"] == 1


@pytest.mark.parametrize("cambio", [
    {"acepto": ""}, {"clave2": "otra-cosa-x"}, {"clave": "corta", "clave2": "corta"}, {"correo": "nada"}, {"teléfono": "abc"},
])
def test_registro_invalido(app, sql, cambio):
    assert app.test_client().post("/registro", data=REGISTRO | cambio).status_code == 200
    assert sql.execute("SELECT count(*) n FROM usuarios").fetchone()["n"] == 0


def test_suspender_y_cambiar_rol_son_inmediatos(entrar, usuarios):
    admin, vol, uid = entrar("admin"), entrar("voluntario"), usuarios["voluntario"]
    admin.post(f"/admin/usuarios/{uid}/rol", data={"rol": "coordinador"})
    assert vol.get("/familias").status_code == 200
    admin.post(f"/admin/usuarios/{uid}/estado", data={"activo": "0"})
    assert vol.get("/familias").status_code == 302
    assert entrar("voluntario").get("/cuenta").status_code == 302
    admin.post(f"/admin/usuarios/{uid}/estado", data={"activo": "1"})
    assert vol.get("/cuenta").status_code == 302  # la sesión vieja no revive
    assert entrar("voluntario").get("/cuenta").status_code == 200


def test_ultimo_admin_protegido(entrar, usuarios, sql):
    admin, uid = entrar("admin"), usuarios["admin"]
    admin.post(f"/admin/usuarios/{uid}/rol", data={"rol": "bodega"})
    admin.post(f"/admin/usuarios/{uid}/estado", data={"activo": "0"})
    assert sql.execute("SELECT rol, activo FROM usuarios WHERE id=%s", (uid,)).fetchone() == {"rol": "admin", "activo": True}
    admin.post(f"/admin/usuarios/{usuarios['bodega']}/rol", data={"rol": "admin"})
    admin.post(f"/admin/usuarios/{uid}/rol", data={"rol": "bodega"})
    assert sql.execute("SELECT rol FROM usuarios WHERE id=%s", (uid,)).fetchone()["rol"] == "bodega"


def test_solicitud_de_voluntario(entrar, usuarios, sql):
    c, admin, uid = entrar("ciudadano"), entrar("admin"), usuarios["ciudadano"]
    c.post("/cuenta/voluntario")
    assert "Pide ser voluntario" in admin.get("/admin/usuarios").text
    admin.post(f"/admin/usuarios/{uid}/rechazar")
    fila = sql.execute("SELECT solicitud_voluntario_en s, rol FROM usuarios WHERE id=%s", (uid,)).fetchone()
    assert fila == {"s": None, "rol": "ciudadano"}


def test_enlace_de_un_solo_uso(app, entrar, usuarios, sql):
    admin, vol, uid = entrar("admin"), entrar("voluntario"), usuarios["voluntario"]

    def pedir():
        r = admin.post(f"/admin/usuarios/{uid}/enlace")
        return re.search(r"/restablecer/[\w-]+", r.text)[0]

    viejo, url = pedir(), pedir()
    anon = app.test_client()
    assert anon.get(viejo).status_code == 404  # pedir otro anula el anterior
    nueva = {"clave": "otra-clave-larga", "clave2": "otra-clave-larga"}
    assert anon.post(url, data=nueva).status_code == 302
    assert anon.post(url, data=nueva).status_code == 404
    assert vol.get("/cuenta").status_code == 302  # se cerraron sus sesiones
    assert entrar("voluntario", "otra-clave-larga").get("/cuenta").status_code == 200
    vencido = pedir()
    sql.execute("UPDATE enlaces_clave SET expira_en = now()")
    assert anon.get(vencido).status_code == 404
    assert "otra-clave-larga" not in str(sql.execute("SELECT * FROM auditoria").fetchall())


def test_cambiar_clave(entrar):
    c, otro = entrar("bodega"), entrar("bodega")
    c.post("/cuenta/clave", data={"actual": CLAVE, "clave": "otra-clave-larga", "clave2": "otra-clave-larga"})
    assert c.get("/cuenta").status_code == 200
    assert otro.get("/cuenta").status_code == 302


def test_rls_en_todas_las_tablas(sql):
    assert sql.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' AND NOT rowsecurity").fetchall() == []
