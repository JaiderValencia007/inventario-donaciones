"""Las pruebas usan su propia base (zonacero_test) y la vacían en cada una."""
import os
from urllib.parse import urlsplit

import psycopg
import pytest
from psycopg.rows import dict_row
from werkzeug.security import generate_password_hash

from zonacero import create_app, db
from zonacero.permisos import ROLES

URL = os.environ.get("TEST_DATABASE_URL", "postgresql://zonacero:zonacero@127.0.0.1:5433/zonacero_test")
assert urlsplit(URL).path.endswith("_test"), "Las pruebas borran todo: solo corren en una base terminada en _test"
CLAVE = "clave-de-prueba"
HASH = generate_password_hash(CLAVE, "pbkdf2:sha256:1000")


@pytest.fixture(scope="session")
def app():
    with psycopg.connect(URL, autocommit=True) as con:
        con.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    app = create_app({"DATABASE_URL": URL, "TESTING": True, "WTF_CSRF_ENABLED": False, "RATELIMIT_ENABLED": False})
    with app.app_context():
        db.migrar()
    yield app
    app.extensions["pool"].close()


@pytest.fixture()
def sql(app):
    """Conexión directa para preparar datos y revisar resultados."""
    with psycopg.connect(URL, autocommit=True, row_factory=dict_row) as con:
        con.execute("TRUNCATE usuarios, enlaces_clave, auditoria, familias, donaciones, entregas RESTART IDENTITY CASCADE")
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
    def lote(producto, vence):
        return sql.execute(
            """INSERT INTO donaciones (producto,categoria,cantidad,unidad,donante,fecha_recepcion,fecha_vencimiento)
               VALUES (%s,'Aseo',10,'kg','X','2020-01-01',%s) RETURNING id""",
            (producto, vence),
        ).fetchone()["id"]
    familia = sql.execute(
        "INSERT INTO familias (documento,sector,integrantes,prioridad,necesidad) VALUES ('1234567','Nápoles',3,'Ninguna','Aseo') RETURNING id"
    ).fetchone()["id"]
    return {"familia": familia, "arroz": lote("Arroz", "2099-01-01"), "vencido": lote("Pan", "2020-02-01")}
