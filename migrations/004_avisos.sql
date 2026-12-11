CREATE TABLE notificaciones (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    usuario_id  INTEGER NOT NULL REFERENCES usuarios(id),
    texto       TEXT NOT NULL,
    url         TEXT NOT NULL,                   -- ruta interna que abre el aviso
    creada_en   TIMESTAMPTZ NOT NULL DEFAULT now(),
    leida_en    TIMESTAMPTZ
);
CREATE INDEX idx_notificaciones_usuario ON notificaciones(usuario_id, id);

-- Un renglón por navegador que aceptó recibir avisos.
CREATE TABLE push_suscripciones (
    id          INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    usuario_id  INTEGER NOT NULL REFERENCES usuarios(id),
    endpoint    TEXT NOT NULL UNIQUE,
    p256dh      TEXT NOT NULL,
    auth        TEXT NOT NULL,
    creada_en   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_push_usuario ON push_suscripciones(usuario_id);

-- Valores que genera la propia app (las llaves para firmar los avisos).
CREATE TABLE ajustes (
    clave  TEXT PRIMARY KEY,
    valor  TEXT NOT NULL
);

-- Cuándo se registró que la familia autorizó el tratamiento de sus datos. NULL = falta pedirla.
ALTER TABLE familias ADD COLUMN autorizacion_en TIMESTAMPTZ;
