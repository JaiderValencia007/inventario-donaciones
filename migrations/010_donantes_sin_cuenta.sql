-- Donar sin cuenta: basta con nombre y teléfono.
-- El teléfono se guarda aparte como un código (HMAC) que no se puede volver a leer: sirve para que,
-- si la persona crea una cuenta con ese mismo teléfono, vea su historial. El número legible se borra igual que antes.
ALTER TABLE ofrecidas ALTER COLUMN donante_id DROP NOT NULL;
ALTER TABLE ofrecidas ADD COLUMN donante_nombre TEXT NOT NULL DEFAULT '';
ALTER TABLE ofrecidas ADD COLUMN donante_clave TEXT;                 -- código del teléfono del donante sin cuenta
ALTER TABLE ofrecidas ADD COLUMN seguimiento TEXT;                   -- enlace secreto para ver en qué va, sin cuenta
ALTER TABLE ofrecidas ADD COLUMN consentimiento TEXT NOT NULL DEFAULT '';  -- versión de la política que aceptó
ALTER TABLE ofrecidas ADD CONSTRAINT ofrecidas_donante CHECK (
    donante_id IS NOT NULL OR (donante_nombre <> '' AND donante_clave IS NOT NULL AND seguimiento IS NOT NULL AND consentimiento <> '')
);
CREATE UNIQUE INDEX idx_ofrecidas_seguimiento ON ofrecidas(seguimiento);
CREATE INDEX idx_ofrecidas_clave ON ofrecidas(donante_clave);
