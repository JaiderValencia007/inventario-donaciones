from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from flask import request

BOGOTA = ZoneInfo("America/Bogota")

CON_VENCIMIENTO = ["Granos y abarrotes", "Frutas y verduras", "Lácteos y refrigerados", "Panadería", "Hidratación", "Medicamentos"]
CATEGORIAS = CON_VENCIMIENTO + ["Insumos médicos", "Equipos de rescate", "Aseo", "Abrigo y cobijas"]
UNIDADES = ["und", "caja", "kg", "L"]
SECTORES = ["Pampalinda", "Cuarto de Legua", "El Refugio", "Santa Isabel", "Nápoles"]
PRIORIDADES = ["Niños menores de 5 años", "Adulto mayor", "Persona con discapacidad", "Madre gestante", "Ninguna"]


def hoy():
    """Fecha en Colombia (el servidor corre en UTC)."""
    return datetime.now(BOGOTA).date()


MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def dia(valor):
    """hoy, ayer, mañana, 10 dic, 10 dic 2025."""
    if valor is None:
        return "—"
    cerca = {0: "hoy", -1: "ayer", 1: "mañana"}.get((valor - hoy()).days)
    return cerca or f"{valor.day} {MESES[valor.month - 1]}" + (f" {valor.year}" if valor.year != hoy().year else "")


def hora(valor):
    if not valor:
        return "—"
    local = valor.astimezone(BOGOTA)
    return f"{dia(local.date())}, {local:%H:%M}"


def hace(valor):
    """Hace 5 min, hace 3 h, hace 2 días."""
    m = max(int((datetime.now(BOGOTA) - valor).total_seconds() // 60), 0)
    if m < 1:
        return "hace un momento"
    if m < 60:
        return f"hace {m} min"
    if m < 1440:
        return f"hace {m // 60} h"
    return f"hace {m // 1440} día{'s' if m >= 2880 else ''}"


def num(valor):
    """55.000 -> 55, 2.500 -> 2.5"""
    texto = f"{Decimal(str(valor)):f}"
    return texto.rstrip("0").rstrip(".") if "." in texto else texto


def unid(unidad, cantidad):
    """«1 persona», no «1 personas»."""
    return "persona" if unidad == "personas" and cantidad == 1 else unidad


def estado_vencimiento(fecha_vencimiento):
    if fecha_vencimiento is None:
        return "Sin vencimiento", "ok"
    dias = (fecha_vencimiento - hoy()).days
    if dias < 0:
        return "Vencido", "bad"
    if dias == 0:
        return "Vence hoy", "warn"
    if dias <= 3:
        return f"Vence en {dias} día{'s' if dias != 1 else ''}", "warn"
    return "Vigente", "ok"


def val(row, name, default=""):
    """Valor de un campo, tanto si row es un registro de la BD como un formulario enviado."""
    if row is None or name not in row.keys():
        return default
    v = row[name]
    if v is None:
        return default
    return num(v) if isinstance(v, Decimal) else v


# ---------------------------------------------------------------- validación de formularios
def numero(texto):
    try:
        n = Decimal(texto)
    except InvalidOperation:
        raise ValueError
    if not n.is_finite() or abs(n) >= 10**9:
        raise ValueError
    return round(n, 3)


def entero(texto):
    n = int(texto)
    if not 0 <= n < 2**31:
        raise ValueError
    return n


def fecha(texto):
    return date.fromisoformat(texto)


def opcion(lista):
    def cast(texto):
        if texto not in lista:
            raise ValueError
        return texto
    return cast


def form_value(name, cast=str):
    value = request.form.get(name, "").replace("\x00", "").strip()
    if not value:
        raise ValueError(f"El campo «{name.replace('_', ' ')}» es obligatorio.")
    try:
        return cast(value)
    except ValueError:
        raise ValueError(f"El campo «{name.replace('_', ' ')}» no es válido.")


def buscado():
    return request.values.get("q", "").replace("\x00", "").strip()
