-- Doble ingreso: además de la contraseña, un código que cambia cada 30 segundos en el celular.
ALTER TABLE usuarios
    ADD COLUMN totp_secreto TEXT,                       -- cifrado con SECRET_KEY; NULL = no lo ha activado
    ADD COLUMN totp_ultimo  BIGINT NOT NULL DEFAULT 0;  -- para que un código no sirva dos veces

-- Códigos de un solo uso por si se pierde el celular. Solo se guarda su huella; al usarlos se borran.
CREATE TABLE codigos_recuperacion (
    usuario_id  INTEGER NOT NULL REFERENCES usuarios(id),
    huella      TEXT NOT NULL,
    PRIMARY KEY (usuario_id, huella)
);
