"""Fotos de evidencia: se validan, se reducen y se guardan en privado (Supabase en producción, disco en local)."""
import json
import urllib.error
import urllib.request
import uuid
from io import BytesIO
from pathlib import Path

from flask import abort, current_app, redirect, request, send_file
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_FOTOS = 5
LADO = 1600
MAX_PIXELES = 60_000_000
BUCKET = "evidencias"
LOCAL = Path(__file__).parent.parent / "instance" / BUCKET


def leer_fotos(campo="fotos"):
    """Fotos del formulario como JPEG reducidos. Se vuelven a codificar: así pierden el GPS y cualquier dato oculto."""
    archivos = [a for a in request.files.getlist(campo) if a.filename]
    if len(archivos) > MAX_FOTOS:
        raise ValueError(f"Puedes subir máximo {MAX_FOTOS} fotos.")
    return [_reducir(a.stream) for a in archivos]


def _reducir(stream):
    try:
        img = Image.open(stream, formats=("JPEG", "PNG", "WEBP"))
        if img.width * img.height > MAX_PIXELES:
            raise ValueError("La foto es demasiado grande.")
        img.draft("RGB", (LADO, LADO))  # en JPEG evita cargar en memoria la foto completa
        img.thumbnail((LADO, LADO))
        img = ImageOps.exif_transpose(img).convert("RGB")
        salida = BytesIO()
        img.info.clear()
        img.save(salida, "JPEG", quality=80)
        return salida.getvalue()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
        raise ValueError("Una de las fotos no se pudo leer. Usa JPG, PNG o WEBP.")


def _supabase(ruta, datos, tipo="application/json", metodo="POST"):
    clave = current_app.config["SUPABASE_SECRET_KEY"]
    pedido = urllib.request.Request(
        f"{current_app.config['SUPABASE_URL'].rstrip('/')}/storage/v1/{ruta}",
        data=datos,
        method=metodo,
        headers={"apikey": clave, "Authorization": f"Bearer {clave}", "Content-Type": tipo},
    )
    with urllib.request.urlopen(pedido, timeout=20) as r:
        return json.load(r)


def _usa_supabase():
    return bool(current_app.config["SUPABASE_URL"] and current_app.config["SUPABASE_SECRET_KEY"])


def crear_bucket():
    """Crea el bucket privado si falta. Devuelve un aviso si algo no quedó bien, o None."""
    if not _usa_supabase():
        return "Las fotos no están configuradas: faltan SUPABASE_URL y SUPABASE_SECRET_KEY." if current_app.config["PRODUCCION"] else None
    try:
        _supabase("bucket", json.dumps({"id": BUCKET, "name": BUCKET, "public": False}).encode())
    except urllib.error.HTTPError as e:
        cuerpo = e.read().decode(errors="replace")
        if "exist" not in cuerpo.lower() and "Duplicate" not in cuerpo:
            return f"No se pudo preparar el almacenamiento de fotos ({e.code}). Revisa SUPABASE_URL y SUPABASE_SECRET_KEY."
    except OSError:
        return "No hubo conexión con el almacenamiento de fotos. Revisa SUPABASE_URL."
    return None


def guardar(fotos):
    """Guarda las fotos y devuelve sus rutas."""
    if not _usa_supabase() and current_app.config["PRODUCCION"]:
        raise ValueError("El almacenamiento de fotos no está configurado. Avisa al administrador.")
    rutas = []
    for foto in fotos:
        ruta = f"{uuid.uuid4().hex}.jpg"
        if _usa_supabase():
            try:
                _supabase(f"object/{BUCKET}/{ruta}", foto, "image/jpeg")
            except (OSError, ValueError):
                current_app.logger.exception("No se pudo guardar una evidencia")
                raise ValueError("No pudimos guardar la foto. Espera un momento e intenta de nuevo.")
        else:
            LOCAL.mkdir(parents=True, exist_ok=True)
            (LOCAL / ruta).write_bytes(foto)
        rutas.append(ruta)
    return rutas


def borrar(rutas):
    """Borra las fotos. Devuelve False si el almacenamiento falló. Borrar una que no existe no es error."""
    if not rutas:
        return True
    try:
        if _usa_supabase():
            _supabase(f"object/{BUCKET}", json.dumps({"prefixes": rutas}).encode(), metodo="DELETE")
        else:
            for ruta in rutas:
                (LOCAL / ruta).unlink(missing_ok=True)
    except (OSError, ValueError):
        current_app.logger.exception("No se pudieron borrar unas fotos")
        return False
    return True


def mostrar(ruta):
    """Respuesta con la foto. Quien llama ya comprobó el permiso."""
    if not _usa_supabase():
        archivo = LOCAL / ruta
        if not archivo.is_file():
            abort(404)
        return send_file(archivo, mimetype="image/jpeg", max_age=0)
    try:
        firmado = _supabase(f"object/sign/{BUCKET}/{ruta}", b'{"expiresIn": 60}')["signedURL"]
    except (OSError, ValueError, KeyError):
        current_app.logger.exception("No se pudo leer una evidencia")
        abort(503)
    r = redirect(f"{current_app.config['SUPABASE_URL'].rstrip('/')}/storage/v1{firmado}")
    r.headers["Cache-Control"] = "no-store"
    return r
