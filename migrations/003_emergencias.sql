CREATE TABLE emergencias (
    id             INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tipo           TEXT NOT NULL,
    gravedad       TEXT NOT NULL CHECK (gravedad IN ('baja','media','alta','critica')),
    descripcion    TEXT NOT NULL,
    referencia     TEXT NOT NULL,                       -- dirección o punto conocido
    lat            DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lng            DOUBLE PRECISION NOT NULL CHECK (lng BETWEEN -180 AND 180),
    precision_m    INTEGER,                             -- del GPS; NULL = el pin se puso a mano
    afectados      INTEGER,
    foto           TEXT,
    estado         TEXT NOT NULL DEFAULT 'reportada'
                   CHECK (estado IN ('reportada','verificada','en_atencion','cerrada','descartada','duplicada')),
    restringida    BOOLEAN NOT NULL DEFAULT FALSE,      -- solo personal autorizado
    lider_id       INTEGER REFERENCES usuarios(id),
    reportada_por  INTEGER NOT NULL REFERENCES usuarios(id),
    reportada_en   TIMESTAMPTZ NOT NULL DEFAULT now(),
    cerrada_en     TIMESTAMPTZ
);
CREATE INDEX idx_emergencias_estado ON emergencias(estado);

CREATE TABLE emergencia_historial (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    emergencia_id  INTEGER NOT NULL REFERENCES emergencias(id),
    fecha          TIMESTAMPTZ NOT NULL DEFAULT now(),
    usuario_id     INTEGER NOT NULL REFERENCES usuarios(id),
    texto          TEXT NOT NULL
);
CREATE INDEX idx_historial_emergencia ON emergencia_historial(emergencia_id, id);

CREATE TABLE necesidades (
    id             INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    emergencia_id  INTEGER NOT NULL REFERENCES emergencias(id),
    clase          TEXT NOT NULL CHECK (clase IN ('insumo','personal')),
    nombre         TEXT NOT NULL,
    cantidad       NUMERIC(12,3) NOT NULL CHECK (cantidad > 0),
    unidad         TEXT NOT NULL,
    urgente        BOOLEAN NOT NULL DEFAULT FALSE,
    activa         BOOLEAN NOT NULL DEFAULT TRUE,
    creada_por     INTEGER NOT NULL REFERENCES usuarios(id),
    creada_en      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_necesidades_emergencia ON necesidades(emergencia_id);

-- Quién lleva qué. Si tiene movimiento_id, salió de la bodega; si no, lo lleva el voluntario por su cuenta.
CREATE TABLE compromisos (
    id              INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    necesidad_id    INTEGER NOT NULL REFERENCES necesidades(id),
    usuario_id      INTEGER NOT NULL REFERENCES usuarios(id),
    cantidad        NUMERIC(12,3) NOT NULL CHECK (cantidad > 0),
    recibida        NUMERIC(12,3) CHECK (recibida > 0 AND recibida <= cantidad),
    estado          TEXT NOT NULL DEFAULT 'comprometido'
                    CHECK (estado IN ('comprometido','en_camino','recibido','cancelado')),
    movimiento_id   INTEGER UNIQUE REFERENCES movimientos(id),
    recibido_por    INTEGER REFERENCES usuarios(id),
    creado_en       TIMESTAMPTZ NOT NULL DEFAULT now(),
    actualizado_en  TIMESTAMPTZ NOT NULL DEFAULT now(),  -- a las 2 horas sin cambios, el compromiso vence
    CHECK ((estado = 'recibido') = (recibida IS NOT NULL))
);
CREATE INDEX idx_compromisos_necesidad ON compromisos(necesidad_id);

ALTER TABLE movimientos DROP CONSTRAINT movimientos_tipo_check;
ALTER TABLE movimientos ADD CONSTRAINT movimientos_tipo_check
    CHECK (tipo IN ('recepcion','entrega','ajuste','prestamo','devolucion','perdida','anulacion','despacho'));
