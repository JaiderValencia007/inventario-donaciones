-- Página pública «Qué donar hoy». Solo hay un punto de entrega.
CREATE TABLE punto_donacion (
    id              INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    recibiendo      BOOLEAN NOT NULL,
    lugar           TEXT NOT NULL,
    horario         TEXT NOT NULL,
    telefono        TEXT NOT NULL,                       -- público; puede ir vacío
    no_llevar       TEXT NOT NULL,                       -- una cosa por renglón
    actualizado_por INTEGER NOT NULL REFERENCES usuarios(id),
    actualizado_en  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE se_necesita (
    id            INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    producto      TEXT NOT NULL,
    nivel         TEXT NOT NULL CHECK (nivel IN ('urgente','sirve','suficiente')),
    agregado_por  INTEGER NOT NULL REFERENCES usuarios(id)
);
CREATE UNIQUE INDEX un_renglon_por_producto ON se_necesita(lower(producto));

-- Cursos de los voluntarios. La foto se borra al resolver la solicitud.
CREATE TABLE certificados (
    id            INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    usuario_id    INTEGER NOT NULL REFERENCES usuarios(id),
    tipo          TEXT NOT NULL,
    entidad       TEXT NOT NULL,
    vence         DATE,                                  -- NULL = no vence
    foto          TEXT,
    estado        TEXT NOT NULL DEFAULT 'pendiente' CHECK (estado IN ('pendiente','aprobado','descartado')),
    enviado_en    TIMESTAMPTZ NOT NULL DEFAULT now(),
    revisado_por  INTEGER REFERENCES usuarios(id),
    revisado_en   TIMESTAMPTZ,
    avisado       SMALLINT NOT NULL DEFAULT 0,           -- 1 = se avisó que vence pronto; 2 = que venció
    CONSTRAINT nadie_se_certifica CHECK (revisado_por <> usuario_id),
    CHECK (estado <> 'aprobado' OR revisado_por IS NOT NULL)
);
CREATE INDEX idx_certificados_usuario ON certificados(usuario_id);
