PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS familias (
    documento     TEXT PRIMARY KEY,           -- documento del representante (código de la familia)
    sector        TEXT NOT NULL,
    integrantes   INTEGER NOT NULL CHECK (integrantes > 0),
    prioridad     TEXT NOT NULL,
    necesidad     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS donaciones (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    producto           TEXT NOT NULL,
    categoria          TEXT NOT NULL,
    cantidad           REAL NOT NULL CHECK (cantidad >= 0),
    unidad             TEXT NOT NULL,
    donante            TEXT NOT NULL,
    fecha_recepcion    TEXT NOT NULL,         -- AAAA-MM-DD
    fecha_vencimiento  TEXT NOT NULL          -- AAAA-MM-DD
);

CREATE TABLE IF NOT EXISTS entregas (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    familia_doc   TEXT NOT NULL REFERENCES familias(documento) ON UPDATE CASCADE ON DELETE RESTRICT,
    donacion_id   INTEGER NOT NULL REFERENCES donaciones(id) ON DELETE RESTRICT,
    cantidad      REAL NOT NULL CHECK (cantidad > 0),
    fecha         TEXT NOT NULL,
    responsable   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_entregas_familia ON entregas(familia_doc, fecha);
