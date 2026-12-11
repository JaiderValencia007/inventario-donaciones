CREATE TABLE usuarios (
    id                       INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nombre                   TEXT NOT NULL,
    email                    TEXT NOT NULL UNIQUE CHECK (email = lower(email)),
    telefono                 TEXT,
    password_hash            TEXT NOT NULL,
    rol                      TEXT NOT NULL DEFAULT 'ciudadano'
                             CHECK (rol IN ('ciudadano','voluntario','bodega','coordinador','admin')),
    activo                   BOOLEAN NOT NULL DEFAULT TRUE,
    solicitud_voluntario_en  TIMESTAMPTZ,                 -- NULL = no hay solicitud pendiente
    consentimiento_en        TIMESTAMPTZ,
    consentimiento_version   TEXT,
    sesion_version           INTEGER NOT NULL DEFAULT 1,  -- al subir, cierra todas las sesiones
    fallos_login             INTEGER NOT NULL DEFAULT 0,
    bloqueado_hasta          TIMESTAMPTZ,
    creado_en                TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE enlaces_clave (
    token_hash  TEXT PRIMARY KEY,                         -- nunca se guarda el token en claro
    usuario_id  INTEGER NOT NULL REFERENCES usuarios(id),
    expira_en   TIMESTAMPTZ NOT NULL,
    usado_en    TIMESTAMPTZ
);

CREATE TABLE auditoria (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    fecha       TIMESTAMPTZ NOT NULL DEFAULT now(),
    usuario_id  INTEGER REFERENCES usuarios(id),          -- NULL = sistema
    accion      TEXT NOT NULL,
    entidad     TEXT NOT NULL,
    entidad_id  INTEGER,
    antes       JSONB,
    despues     JSONB
);

CREATE TABLE familias (
    id           INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    documento    TEXT NOT NULL UNIQUE,                    -- documento del representante
    sector       TEXT NOT NULL,
    integrantes  INTEGER NOT NULL CHECK (integrantes > 0),
    prioridad    TEXT NOT NULL,
    necesidad    TEXT NOT NULL
);

CREATE TABLE donaciones (
    id                 INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    producto           TEXT NOT NULL,
    categoria          TEXT NOT NULL,
    cantidad           NUMERIC(12,3) NOT NULL CHECK (cantidad >= 0),
    unidad             TEXT NOT NULL,
    donante            TEXT NOT NULL,
    fecha_recepcion    DATE NOT NULL,
    fecha_vencimiento  DATE NOT NULL,
    registrado_por     INTEGER REFERENCES usuarios(id)
);

CREATE TABLE entregas (
    id              INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    familia_id      INTEGER NOT NULL REFERENCES familias(id) ON DELETE RESTRICT,
    donacion_id     INTEGER NOT NULL REFERENCES donaciones(id) ON DELETE RESTRICT,
    cantidad        NUMERIC(12,3) NOT NULL CHECK (cantidad > 0),
    fecha           DATE NOT NULL,
    responsable     TEXT NOT NULL,
    registrado_por  INTEGER REFERENCES usuarios(id)
);

CREATE INDEX idx_entregas_familia ON entregas(familia_id, fecha);
CREATE INDEX idx_entregas_donacion ON entregas(donacion_id);
