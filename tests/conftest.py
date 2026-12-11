"""Las pruebas usan su propia base (zonacero_test) y la vacían en cada una."""
import os
from concurrent.futures import Future
from urllib.parse import urlsplit

import psycopg
import pytest
from psycopg.rows import dict_row
from werkzeug.security import generate_password_hash

from zonacero import avisos, create_app, db, fotos
from zonacero.permisos import ROLES

URL = os.environ.get("TEST_DATABASE_URL", "postgresql://zonacero:zonacero@127.0.0.1:5433/zonacero_test")
assert urlsplit(URL).path.endswith("_test"), "Las pruebas borran todo: solo corren en una base terminada en _test"
CLAVE = "clave-de-prueba"
HASH = generate_password_hash(CLAVE, "pbkdf2:sha256:1000")


@pytest.fixture(scope="session")
def app(tmp_path_factory):
    with psycopg.connect(URL, autocommit=True) as con:
        con.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    app = create_app({"DATABASE_URL": URL, "TESTING": True, "WTF_CSRF_ENABLED": False, "RATELIMIT_ENABLED": False, "DOBLE_OBLIGATORIO": False})
    class AlInstante:
        """Envía los avisos en el momento, sin hilos."""
        def submit(self, f, *a):
            f(*a)
            return Future()

    app.extensions["push"] = AlInstante()
    fotos.LOCAL = tmp_path_factory.mktemp("evidencias")
    with app.app_context():
        db.migrar()
        avisos.crear_llaves()
    yield app
    app.extensions["pool"].close()


@pytest.fixture()
def sql(app):
    """Conexión directa para preparar datos y revisar resultados."""
    with psycopg.connect(URL, autocommit=True, row_factory=dict_row) as con:
        con.execute("TRUNCATE usuarios, enlaces_clave, auditoria, familias, donaciones, movimientos, evidencias RESTART IDENTITY CASCADE")
        yield con


@pytest.fixture()
def usuarios(sql):
    return {
        rol: sql.execute(
            "INSERT INTO usuarios (nombre,email,password_hash,rol) VALUES (%s,%s,%s,%s) RETURNING id",
            (rol, f"{rol}@x.co", HASH, rol),
        ).fetchone()["id"]
        for rol in ROLES
    }


@pytest.fixture()
def entrar(app, usuarios):
    def _entrar(rol, clave=CLAVE):
        c = app.test_client()
        c.post("/entrar", data={"email": f"{rol}@x.co", "clave": clave})
        return c
    return _entrar


@pytest.fixture()
def datos(sql):
    def lote(producto, vence, tipo="consumible"):
        id = sql.execute(
            """INSERT INTO donaciones (producto,categoria,cantidad,unidad,donante,fecha_recepcion,fecha_vencimiento,tipo,activo)
               VALUES (%s,'Aseo',10,'kg','X','2020-01-01',%s,%s,TRUE) RETURNING id""",
            (producto, vence, tipo),
        ).fetchone()["id"]
        sql.execute("INSERT INTO movimientos (donacion_id,tipo,cantidad,delta,estado,fecha) VALUES (%s,'recepcion',10,10,'aprobado','2020-01-01')", (id,))
        return id
    familia = sql.execute(
        "INSERT INTO familias (documento,sector,integrantes,prioridad,necesidad) VALUES ('1234567','Nápoles',3,'Ninguna','Aseo') RETURNING id"
    ).fetchone()["id"]
    return {"familia": familia, "arroz": lote("Arroz", "2099-01-01"), "vencido": lote("Pan", "2020-02-01"), "camilla": lote("Camilla", None, "equipo")}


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
