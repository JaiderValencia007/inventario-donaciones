-- Donaciones que una persona ofrece desde la app, antes de que lleguen a la bodega.
-- Recorrido: por_recoger → asignada → registrada (o por_recibir → registrada si la lleva el donante).
-- Al quedar registrada ya existe una recepción pendiente: desde ahí manda el movimiento (aprobado = suma al stock).
CREATE TABLE ofrecidas (
    id              INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    donante_id      INTEGER NOT NULL REFERENCES usuarios(id),
    producto        TEXT NOT NULL,
    categoria       TEXT NOT NULL,
    cantidad        NUMERIC(12,3) NOT NULL CHECK (cantidad > 0),
    unidad          TEXT NOT NULL,
    vence           DATE,
    nota            TEXT NOT NULL DEFAULT '',
    foto            TEXT,                                -- opcional, la sube el donante
    modo            TEXT NOT NULL CHECK (modo IN ('recoger','llevar')),
    direccion       TEXT NOT NULL DEFAULT '',            -- dirección y teléfono se borran cuando ya no hacen falta
    telefono        TEXT NOT NULL DEFAULT '',
    cuando          TEXT NOT NULL DEFAULT '',            -- cuándo pueden pasar, o cuándo la lleva
    estado          TEXT NOT NULL CHECK (estado IN ('por_recoger','asignada','por_recibir','registrada','cancelada')),
    recoge_id       INTEGER REFERENCES usuarios(id),
    movimiento_id   INTEGER REFERENCES movimientos(id),
    motivo          TEXT NOT NULL DEFAULT '',            -- por qué se canceló
    creada_en       TIMESTAMPTZ NOT NULL DEFAULT now(),
    actualizada_en  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (estado <> 'asignada' OR recoge_id IS NOT NULL),
    CHECK ((estado = 'registrada') = (movimiento_id IS NOT NULL))
);
CREATE INDEX idx_ofrecidas_donante ON ofrecidas(donante_id);
CREATE INDEX idx_ofrecidas_estado ON ofrecidas(estado);
CREATE UNIQUE INDEX idx_ofrecidas_movimiento ON ofrecidas(movimiento_id);
