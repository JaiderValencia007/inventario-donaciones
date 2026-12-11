-- Zona en la que un voluntario quiere recibir emergencias. Se guarda aproximada (unos 100 m). NULL = todas.
ALTER TABLE usuarios
    ADD COLUMN zona_lat DOUBLE PRECISION,
    ADD COLUMN zona_lng DOUBLE PRECISION,
    ADD COLUMN zona_km  INTEGER CHECK (zona_km > 0),
    ADD CONSTRAINT zona_completa CHECK (num_nulls(zona_lat, zona_lng, zona_km) IN (0, 3));

ALTER TABLE emergencias
    ADD COLUMN verificada_en TIMESTAMPTZ,
    ADD COLUMN ampliada_en   TIMESTAMPTZ,   -- cuándo se avisó también a los voluntarios de otras zonas
    ADD COLUMN clave_envio   UUID;          -- la pone el celular: un reporte reenviado no se duplica
CREATE UNIQUE INDEX un_envio_una_emergencia ON emergencias(reportada_por, clave_envio);

-- Quién está en el punto. Solo lo que la persona marca: no se rastrea su ubicación.
CREATE TABLE presencias (
    id             INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    emergencia_id  INTEGER NOT NULL REFERENCES emergencias(id),
    usuario_id     INTEGER NOT NULL REFERENCES usuarios(id),
    llegada_en     TIMESTAMPTZ NOT NULL DEFAULT now(),
    visto_en       TIMESTAMPTZ NOT NULL DEFAULT now(),  -- la última vez que dijo que está bien
    recordado_en   TIMESTAMPTZ,
    alertado_en    TIMESTAMPTZ,
    salida_en      TIMESTAMPTZ
);
CREATE UNIQUE INDEX un_punto_a_la_vez ON presencias(usuario_id) WHERE salida_en IS NULL;
CREATE INDEX idx_presencias_emergencia ON presencias(emergencia_id);
