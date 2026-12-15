"""Roles y permisos. Toda vista necesita @publico o @requiere(...); sin marca, se niega."""
from flask import abort, current_app, redirect, request, url_for
from flask_login import current_user

ROLES = {
    "ciudadano": "Ciudadano",
    "voluntario": "Voluntario",
    "bodega": "Encargado de bodega",
    "coordinador": "Coordinador de emergencias",
    "admin": "Administrador",
}

PERMISOS = {
    "cuenta": set(ROLES),
    "inventario.ver": {"voluntario", "bodega", "coordinador", "admin"},
    "inventario.ajustar": {"bodega", "admin"},
    "movimientos.registrar": {"voluntario", "bodega", "coordinador", "admin"},
    "movimientos.ver_todos": {"bodega", "coordinador", "admin"},  # los demás solo ven lo que registraron
    "movimientos.aprobar": {"bodega", "admin"},
    "familias.ver": {"bodega", "coordinador", "admin"},
    "familias.editar": {"coordinador", "admin"},
    "emergencias.ver": set(ROLES),  # incluye reportar
    "emergencias.responder": {"voluntario", "bodega", "coordinador", "admin"},
    "emergencias.gestionar": {"coordinador", "admin"},
    "emergencias.despachar": {"bodega", "admin"},
    "donar.editar": {"bodega", "coordinador", "admin"},
    "donar.ofrecer": set(ROLES),  # cualquiera con cuenta registra lo que quiere donar
    "recogidas.recoger": {"voluntario", "bodega", "coordinador", "admin"},  # el voluntario ya pasó la verificación de identidad
    "recogidas.gestionar": {"bodega", "coordinador", "admin"},
    "certificados.revisar": {"coordinador", "admin"},
    "usuarios.gestionar": {"admin"},
    "auditoria.ver": {"admin"},
}


def puede(permiso):
    return current_user.is_authenticated and current_user.rol in PERMISOS[permiso]


def requiere(permiso):
    assert permiso in PERMISOS, permiso

    def marcar(f):
        f.permiso = permiso
        return f
    return marcar


def publico(f):
    f.publico = True
    return f


def verificar_acceso():
    """before_request global: lo que no está permitido explícitamente, se niega."""
    if request.endpoint is None or request.endpoint == "static":
        return None
    vista = current_app.view_functions[request.endpoint]
    if getattr(vista, "publico", False):
        return None
    if not current_user.is_authenticated:
        siguiente = request.full_path.rstrip("?") if request.method == "GET" else None
        return redirect(url_for("auth.login", next=siguiente))
    permiso = getattr(vista, "permiso", None)
    if permiso is None or not puede(permiso):
        abort(403)
    from . import doble
    if doble.obligatorio() and not current_user.doble and request.blueprint != "doble" and request.endpoint != "auth.salir":
        return redirect(url_for("doble.configurar"))
    return None
