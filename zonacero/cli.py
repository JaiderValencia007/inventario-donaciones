"""Comandos: flask migrar | crear-admin | datos-demo"""
from datetime import timedelta
from urllib.parse import urlsplit

import click
from werkzeug.security import generate_password_hash

from . import avisos, db as base, fotos, identidad
from .permisos import ROLES
from .util import hoy

CLAVE_DEMO = "zonacero-demo"


def init_app(app):
    @app.cli.command("migrar")
    def migrar():
        """Crea o actualiza las tablas."""
        click.echo(", ".join(base.migrar()) or "La base ya está al día.")
        avisos.crear_llaves()
        if aviso := fotos.crear_bucket():
            click.echo(f"AVISO: {aviso}", err=True)
        identidad.limpiar()

    @app.cli.command("crear-admin")
    @click.option("--nombre", prompt=True)
    @click.option("--email", prompt="Correo")
    @click.password_option("--clave", prompt="Contraseña (mínimo 10 caracteres)")
    def crear_admin(nombre, email, clave):
        """Crea el primer administrador (o recupera el acceso de uno existente)."""
        if len(clave) < 10:
            raise click.ClickException("La contraseña debe tener al menos 10 caracteres.")
        con = base.get_db()
        fila = con.execute(
            """INSERT INTO usuarios (nombre,email,password_hash,rol) VALUES (%s,%s,%s,'admin')
               ON CONFLICT (email) DO UPDATE SET rol='admin', activo=TRUE, password_hash=EXCLUDED.password_hash,
                 sesion_version=usuarios.sesion_version+1, solicitud_voluntario_en=NULL,
                 totp_secreto=NULL, totp_ultimo=0,
                 fallos_login=0, bloqueado_hasta=NULL RETURNING id""",
            (nombre.strip(), email.strip().lower(), generate_password_hash(clave)),
        ).fetchone()
        con.execute("DELETE FROM codigos_recuperacion WHERE usuario_id=%s", (fila["id"],))
        base.auditar("crear administrador", "usuario", fila["id"])
        con.commit()
        click.echo("Administrador listo.")

    @app.cli.command("datos-demo")
    def datos_demo():
        """Carga datos de ejemplo. Solo en una base local y vacía."""
        if app.config["PRODUCCION"] or urlsplit(app.config["DATABASE_URL"]).hostname not in ("localhost", "127.0.0.1"):
            raise click.ClickException("Los datos de ejemplo tienen claves conocidas: solo se cargan en una base local.")
        con = base.get_db()
        if con.execute("SELECT 1 FROM usuarios LIMIT 1").fetchone() or con.execute("SELECT 1 FROM donaciones LIMIT 1").fetchone():
            raise click.ClickException("La base ya tiene datos.")

        def d(n):
            return hoy() + timedelta(days=n)

        cur = con.cursor()
        cur.executemany(
            "INSERT INTO usuarios (nombre,email,telefono,password_hash,rol) VALUES (%s,%s,'3000000000',%s,%s)",
            [(f"Demo {rol}", f"{rol}@demo.co", generate_password_hash(CLAVE_DEMO), rol) for rol in ROLES],
        )
        cur.executemany(
            "INSERT INTO familias (documento,sector,integrantes,prioridad,necesidad) VALUES (%s,%s,%s,%s,%s)",
            [
                ("1144203571", "Pampalinda", 5, "Niños menores de 5 años", "Lácteos y refrigerados"),
                ("31982465", "Cuarto de Legua", 3, "Adulto mayor", "Granos y abarrotes"),
                ("1107845120", "Pampalinda", 6, "Niños menores de 5 años", "Frutas y verduras"),
                ("66874103", "El Refugio", 2, "Persona con discapacidad", "Granos y abarrotes"),
            ],
        )
        cur.executemany(
            "INSERT INTO donaciones (producto,categoria,cantidad,unidad,donante,fecha_recepcion,fecha_vencimiento,activo) VALUES (%s,%s,%s,%s,%s,%s,%s,TRUE)",
            [
                ("Arroz", "Granos y abarrotes", 55, "kg", "Tienda Don Julio", d(-6), d(120)),
                ("Fríjol", "Granos y abarrotes", 24, "kg", "Supermercado El Vecino", d(-5), d(200)),
                ("Leche", "Lácteos y refrigerados", 24, "L", "Tienda Don Julio", d(-2), d(3)),
                ("Pan tajado", "Panadería", 20, "und", "Panadería La Espiga", d(-1), d(2)),
                ("Plátano", "Frutas y verduras", 40, "und", "Fruver Los Andes", d(-2), d(6)),
                ("Tomate", "Frutas y verduras", 12, "kg", "Fruver Los Andes", d(-7), d(-1)),
                ("Suero fisiológico", "Insumos médicos", 30, "und", "Farmacia Central", d(-3), d(400)),
                ("Camilla", "Equipos de rescate", 4, "und", "Cruz Roja", d(-10), None),
            ],
        )
        con.execute("UPDATE donaciones SET tipo='equipo' WHERE producto='Camilla'")
        con.execute(
            """INSERT INTO movimientos (donacion_id,tipo,cantidad,delta,estado,fecha,resuelto_en)
               SELECT id,'recepcion',cantidad,cantidad,'aprobado',fecha_recepcion,now() FROM donaciones"""
        )
        con.commit()
        click.echo(f"Usuarios: {', '.join(r + '@demo.co' for r in ROLES)}. Contraseña: {CLAVE_DEMO}")
