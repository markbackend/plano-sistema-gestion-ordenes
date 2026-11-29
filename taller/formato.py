"""Datos argentinos: montos, teléfonos, fechas y textos para buscar (tema 17 de la guía).

En la base: montos en centavos (int), fechas UTC en texto ISO con 'Z', teléfonos 549..., patentes en mayúsculas.
Con formato local solo al mostrar.
"""

import re
import unicodedata
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from zoneinfo import ZoneInfo

ESTADOS = ["recibido", "en_diagnostico", "presupuestado", "aprobado", "en_reparacion", "listo", "entregado"]
NOMBRE_ESTADO = {
    "recibido": "Recibido", "en_diagnostico": "En diagnóstico", "presupuestado": "Presupuestado",
    "aprobado": "Aprobado", "en_reparacion": "En reparación", "listo": "Listo para retirar", "entregado": "Entregado",
}
# Color de la etiqueta en las páginas: ok (verde), alerta (amarillo), error (rojo) o vacío (gris)
COLOR_ESTADO = {"recibido": "", "en_diagnostico": "", "presupuestado": "alerta", "aprobado": "ok",
                "en_reparacion": "", "listo": "ok", "entregado": ""}
NOMBRE_TIPO_ITEM = {"mano_obra": "Mano de obra", "repuesto": "Repuesto"}
IVAS_VALIDOS = (Decimal("0"), Decimal("10.5"), Decimal("21"), Decimal("27"))  # alícuotas de IVA en Argentina
NOMBRE_DECISION = {"pendiente": "Esperando respuesta", "aprobado": "Aprobado", "rechazado": "Rechazado"}


# ------------------------------------------------------------------ dinero
def pesos(centavos: int | None) -> str:
    """1234550 -> '$ 12.345,50' sin depender del locale del servidor."""
    v = (Decimal(centavos or 0) / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
    texto = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if v < 0 else "") + "$ " + texto


def numero_ar(centavos: int) -> str:
    """Igual que pesos() pero sin el signo $ (las plantillas de WhatsApp rechazan '$' en variables)."""
    return pesos(centavos).replace("$ ", "")


def monto_a_centavos(texto: str | int | float | Decimal) -> int:
    """'$ 1.234,50' / '1234,5' / '1234.50' / '15000' -> centavos. Rechaza lo ambiguo y lo negativo."""
    if isinstance(texto, bool):
        raise ValueError("Monto inválido")
    if isinstance(texto, (int, Decimal)):
        valor = Decimal(texto)
    else:
        s = str(texto).replace("$", "").replace("\xa0", "").replace(" ", "").strip()
        if not s:
            raise ValueError("Falta el monto")
        if "," in s and "." in s:
            if s.rfind(",") < s.rfind("."):
                raise ValueError("Monto ambiguo: escribilo como 1.234,50")
            s = s.replace(".", "").replace(",", ".")
        elif "," in s:
            if s.count(",") > 1:
                raise ValueError("Monto inválido")
            s = s.replace(",", ".")
        elif s.count(".") > 1 or re.fullmatch(r"\d{1,3}\.\d{3}", s):
            # "12.000" es doce mil (punto de miles), no doce pesos
            s = s.replace(".", "")
        if not re.fullmatch(r"\d+(\.\d{1,2})?", s):
            raise ValueError("Monto inválido: usá solo números, por ejemplo 15.000 o 1.234,50")
        valor = Decimal(s)
    try:
        if not valor.is_finite() or valor < 0:
            raise ValueError("El monto no puede ser negativo")
        centavos = int((valor * 100).quantize(Decimal("1"), ROUND_HALF_UP))
    except InvalidOperation:
        raise ValueError("Monto inválido") from None
    if centavos > 100_000_000_000:  # mil millones de pesos
        raise ValueError("Monto demasiado grande")
    return centavos


def cantidad(texto: str | int) -> Decimal:
    """'1', '1,5', '2.25' -> Decimal con hasta 2 decimales, mayor que cero."""
    s = str(texto).strip().replace(",", ".")
    if not re.fullmatch(r"\d{1,6}(\.\d{1,2})?", s):
        raise ValueError("Cantidad inválida: usá números como 1 o 1,5")
    valor = Decimal(s)
    if valor <= 0:
        raise ValueError("La cantidad tiene que ser mayor que cero")
    return valor


def cantidad_texto(valor: Decimal | str) -> str:
    v = Decimal(valor).normalize()
    texto = f"{v:f}"
    return texto.replace(".", ",")


def porcentaje(texto: str) -> Decimal:
    s = str(texto).strip().replace(",", ".").replace("%", "")
    if not re.fullmatch(r"\d{1,2}(\.\d{1,2})?", s):
        raise ValueError("IVA inválido")
    return Decimal(s)


# ------------------------------------------------------------------ teléfonos, patentes, textos
def telefono_whatsapp_ar(texto: str) -> str:
    """'011 15 5897-3378' -> '5491158973378'. Acepta también números de otros países con +."""
    crudo = texto.strip()
    d = re.sub(r"\D", "", crudo).removeprefix("00")
    if crudo.startswith("+") and not d.startswith("54"):
        if not 8 <= len(d) <= 15:
            raise ValueError("Teléfono internacional inválido")
        return d
    if d.startswith("54"):
        d = d[2:].removeprefix("9")
    d = d.removeprefix("0")
    if len(d) == 12:  # trae el 15 después del código de área
        for k in (2, 3, 4):
            if d[k:k + 2] == "15":
                d = d[:k] + d[k + 2:]
                break
    if len(d) != 10:
        raise ValueError("No entendí el teléfono: escribilo con código de área, por ejemplo 351 555-1234")
    return "549" + d


def telefono_lindo(telefono: str | None) -> str:
    if not telefono:
        return ""
    if telefono.startswith("549") and len(telefono) == 13:
        # El código de área tiene 2 a 4 cifras; se usa 11 (AMBA) o 3 cifras, el caso más común. Solo es para leerlo.
        resto = telefono[3:]
        area = 2 if resto.startswith("11") else 3
        return f"+54 9 {resto[:area]} {resto[area:-4]}-{resto[-4:]}"
    return "+" + telefono


def miles(numero: str | int) -> str:
    """'84300' -> '84.300' (kilómetros, cantidades enteras)."""
    try:
        return f"{int(numero):,}".replace(",", ".")
    except (TypeError, ValueError):
        return str(numero)


def identificador(texto: str) -> str:
    """Patente / número de serie: mayúsculas, sin espacios ni guiones ('ab 123 cd' -> 'AB123CD')."""
    return re.sub(r"[^0-9A-Z]", "", sin_acentos(texto).upper())


def sin_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")


def para_buscar(texto: str) -> str:
    """'José Pérez ' -> 'jose perez' (para buscar sin importar acentos ni mayúsculas)."""
    return " ".join(sin_acentos(texto).lower().split())


def email_valido(texto: str) -> str:
    s = texto.strip()
    if s and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", s):
        raise ValueError("Email inválido")
    return s.lower()


# ------------------------------------------------------------------ fechas
def ahora_utc() -> datetime:
    return datetime.now(timezone.utc)


def a_texto(momento: datetime) -> str:
    if momento.tzinfo is None:
        raise ValueError("Fecha sin zona horaria")
    return momento.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def de_texto(texto: str) -> datetime:
    return datetime.strptime(texto, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def fecha_local(texto: str | None, zona: ZoneInfo, con_hora: bool = True) -> str:
    if not texto:
        return ""
    local = de_texto(texto).astimezone(zona)
    return local.strftime("%d/%m/%Y %H:%M" if con_hora else "%d/%m/%Y")
