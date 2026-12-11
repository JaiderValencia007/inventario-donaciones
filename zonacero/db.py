"""Conexión a Postgres, migraciones y auditoría."""
import atexit
import json
from pathlib import Path

from flask import current_app, g
from flask_login import current_user
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

MIGRACIONES = Path(__file__).parent.parent / "migrations"


def init_app(app):
    # Se abre en la primera consulta, para que importar la app no exija base de datos.
    app.extensions["pool"] = ConnectionPool(
        app.config["DATABASE_URL"],
        min_size=1,
        max_size=4,
        timeout=15,
        open=False,
        check=ConnectionPool.check_connection,
        kwargs={"row_factory": dict_row},
    )
    atexit.register(app.extensions["pool"].close)
    app.teardown_appcontext(cerrar_db)


def get_db():
    if "db" not in g:
        pool = current_app.extensions["pool"]
        pool.open()
        g.db = pool.getconn()
    return g.db


def cerrar_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        try:
            if not db.closed:
                db.rollback()  # lo que no tuvo commit explícito no se guarda
        finally:
            current_app.extensions["pool"].putconn(db)


def migrar():
    """Aplica, en orden, las migraciones pendientes. Devuelve sus nombres."""
    db = get_db()
    aplicadas = []
    db.execute("SELECT pg_advisory_xact_lock(740021)")
    db.execute("CREATE TABLE IF NOT EXISTS schema_migrations (nombre TEXT PRIMARY KEY, aplicada_en TIMESTAMPTZ NOT NULL DEFAULT now())")
    hechas = {r["nombre"] for r in db.execute("SELECT nombre FROM schema_migrations")}
    for archivo in sorted(MIGRACIONES.glob("*.sql")):
        if archivo.name not in hechas:
            db.execute(archivo.read_text(encoding="utf-8"))
            db.execute("INSERT INTO schema_migrations (nombre) VALUES (%s)", (archivo.name,))
            aplicadas.append(archivo.name)
    # Supabase publica las tablas por su API: con RLS y sin políticas solo entra el backend.
    db.execute("""
        DO $$ DECLARE t RECORD; BEGIN
            FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = current_schema() AND NOT rowsecurity LOOP
                EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t.tablename);
            END LOOP;
        END $$""")
    db.commit()
    return aplicadas


def _json(datos):
    if datos is None:
        return None
    return Jsonb(dict(datos), dumps=lambda o: json.dumps(o, default=str, ensure_ascii=False))


def auditar(accion, entidad, entidad_id=None, antes=None, despues=None, usuario_id=None):
    """Deja constancia en la misma transacción del cambio: o se guardan ambos o ninguno."""
    if usuario_id is None and current_user and current_user.is_authenticated:
        usuario_id = current_user.id
    get_db().execute(
        "INSERT INTO auditoria (usuario_id,accion,entidad,entidad_id,antes,despues) VALUES (%s,%s,%s,%s,%s,%s)",
        (usuario_id, accion, entidad, entidad_id, _json(antes), _json(despues)),
    )
