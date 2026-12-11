-- Cada donación es un lote. Su cantidad es lo disponible y solo cambia por medio de movimientos.
ALTER TABLE donaciones
    ADD COLUMN tipo TEXT NOT NULL DEFAULT 'consumible' CHECK (tipo IN ('consumible','equipo')),
    ADD COLUMN activo BOOLEAN NOT NULL DEFAULT TRUE,      -- FALSE hasta que se aprueba su recepción
    ALTER COLUMN fecha_vencimiento DROP NOT NULL;
ALTER TABLE donaciones ALTER COLUMN activo SET DEFAULT FALSE;

-- delta es el efecto sobre lo disponible. Si resta, se aplica al registrar (reserva) y se devuelve al rechazar;
-- si suma, se aplica al aprobar. Por eso siempre se cumple:
--   donaciones.cantidad = suma(delta de aprobados y anulados) + suma(delta negativo de pendientes)
CREATE TABLE movimientos (
    id              INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    donacion_id     INTEGER NOT NULL REFERENCES donaciones(id),
    tipo            TEXT NOT NULL CHECK (tipo IN ('recepcion','entrega','ajuste','prestamo','devolucion','perdida','anulacion')),
    cantidad        NUMERIC(12,3) NOT NULL CHECK (cantidad > 0),
    delta           NUMERIC(12,3) NOT NULL CHECK (abs(delta) IN (0, cantidad)),
    estado          TEXT NOT NULL DEFAULT 'pendiente'
                    CHECK (estado IN ('pendiente','aprobado','rechazado','cancelado','anulado')),
    fecha           DATE NOT NULL,
    familia_id      INTEGER REFERENCES familias(id),
    persona         TEXT,                                 -- quien entrega, o quien tiene el equipo prestado
    motivo          TEXT,
    refiere_a       INTEGER REFERENCES movimientos(id),   -- préstamo que se devuelve o movimiento que se anula
    registrado_por  INTEGER REFERENCES usuarios(id),      -- NULL = anterior al Sprint 2
    registrado_en   TIMESTAMPTZ NOT NULL DEFAULT now(),
    resuelto_por    INTEGER REFERENCES usuarios(id),
    resuelto_en     TIMESTAMPTZ,
    motivo_rechazo  TEXT,
    -- Nadie aprueba ni rechaza lo propio: lo impide la base, no solo la aplicación.
    CONSTRAINT nadie_aprueba_lo_propio CHECK (
        estado IN ('pendiente','cancelado') OR registrado_por IS NULL OR resuelto_por <> registrado_por
    )
);

CREATE INDEX idx_movimientos_donacion ON movimientos(donacion_id);
CREATE INDEX idx_movimientos_familia ON movimientos(familia_id, fecha);
CREATE INDEX idx_movimientos_refiere ON movimientos(refiere_a);
CREATE INDEX idx_movimientos_pendientes ON movimientos(registrado_en) WHERE estado = 'pendiente';
CREATE UNIQUE INDEX una_anulacion_viva ON movimientos(refiere_a)
    WHERE tipo = 'anulacion' AND estado IN ('pendiente','aprobado');

CREATE TABLE evidencias (
    id             INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    movimiento_id  INTEGER NOT NULL REFERENCES movimientos(id),
    ruta           TEXT NOT NULL UNIQUE,
    subida_por     INTEGER NOT NULL REFERENCES usuarios(id),
    subida_en      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_evidencias_movimiento ON evidencias(movimiento_id);

-- Lo que ya existía pasa al historial como aprobado.
INSERT INTO movimientos (donacion_id, tipo, cantidad, delta, estado, fecha, motivo, registrado_por, resuelto_en)
SELECT d.id, 'recepcion', t.total, t.total, 'aprobado', d.fecha_recepcion, 'Registro anterior al control de evidencias', NULL, now()
FROM donaciones d
CROSS JOIN LATERAL (
    SELECT d.cantidad + COALESCE(SUM(e.cantidad), 0) AS total FROM entregas e WHERE e.donacion_id = d.id
) t
WHERE t.total > 0;

INSERT INTO movimientos (donacion_id, tipo, cantidad, delta, estado, fecha, familia_id, persona, motivo, resuelto_en)
SELECT donacion_id, 'entrega', cantidad, -cantidad, 'aprobado', fecha, familia_id, responsable,
       'Registro anterior al control de evidencias', now()
FROM entregas ORDER BY id;

DROP TABLE entregas;
