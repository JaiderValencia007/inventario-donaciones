-- Fotos con las que una persona demuestra quién es para ser voluntaria.
-- Son temporales: al resolver la solicitud se borran los archivos y después este renglón.
CREATE TABLE identificaciones (
    id           INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    usuario_id   INTEGER NOT NULL REFERENCES usuarios(id),
    frente       TEXT NOT NULL,
    reverso      TEXT NOT NULL,
    selfie       TEXT NOT NULL,
    enviada_en   TIMESTAMPTZ NOT NULL DEFAULT now(),
    resuelta_en  TIMESTAMPTZ                      -- con fecha = falta borrar sus archivos
);
CREATE UNIQUE INDEX una_identificacion_pendiente ON identificaciones(usuario_id) WHERE resuelta_en IS NULL;

-- Lo único que queda: cuándo y quién comprobó la identidad.
ALTER TABLE usuarios ADD COLUMN verificado_en TIMESTAMPTZ, ADD COLUMN verificado_por INTEGER REFERENCES usuarios(id);

-- Las solicitudes anteriores no traían identificación: se les pide.
INSERT INTO notificaciones (usuario_id, texto, url)
SELECT id, 'Para ser voluntario, ahora debes enviar la foto de tu cédula y una selfie.', '/voluntario'
FROM usuarios WHERE rol='ciudadano' AND solicitud_voluntario_en IS NOT NULL;
UPDATE usuarios SET solicitud_voluntario_en=NULL WHERE solicitud_voluntario_en IS NOT NULL;
