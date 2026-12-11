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
    # Voluntarios y coordinadores registrarán recepciones y entregas en el Sprint 2, cuando exista la aprobación.
    "inventario.editar": {"bodega", "admin"},
    "familias.ver": {"bodega", "coordinador", "admin"},
    "familias.editar": {"coordinador", "admin"},
    "entregas.ver": {"bodega", "coordinador", "admin"},
    "entregas.editar": {"bodega", "admin"},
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
    return None
