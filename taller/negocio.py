"""Datos del negocio y campos configurables (negocio.json). Para otro rubro solo se cambia ese archivo."""

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from .formato import ESTADOS, IVAS_VALIDOS, identificador, porcentaje


class ErrorNegocio(ValueError):
    pass


@dataclass(frozen=True)
class Campo:
    clave: str
    etiqueta: str
    obligatorio: bool = False
    tipo: str = "texto"            # texto | numero
    opciones: tuple[str, ...] = ()
    es_identificador: bool = False  # patente, número de serie: se busca y no se repite

    def limpiar(self, valor: str | None) -> str:
        """Valida un valor que viene del formulario. Devuelve texto ('' si está vacío)."""
        texto = " ".join(str(valor or "").split())[:120]
        if not texto:
            if self.obligatorio:
                raise ValueError(f"Falta {self.etiqueta.lower()}")
            return ""
        if self.tipo == "numero":
            limpio = texto.replace(".", "").replace(" ", "")
            if not limpio.isdigit() or len(limpio) > 9:
                raise ValueError(f"{self.etiqueta}: tiene que ser un número entero")
            return str(int(limpio))
        if self.opciones and texto not in self.opciones:
            raise ValueError(f"{self.etiqueta}: opción inválida")
        if self.es_identificador:
            ident = identificador(texto)
            if not 2 <= len(ident) <= 30:
                raise ValueError(f"{self.etiqueta} inválida")
            return ident
        return texto


@dataclass(frozen=True)
class Negocio:
    nombre: str
    direccion: str = ""
    telefono: str = ""
    email: str = ""
    cuit: str = ""
    nombre_equipo: str = "Vehículo"
    iva_por_defecto: Decimal = Decimal("21")
    validez_presupuesto_dias: int = 7
    pie_presupuesto: str = ""
    avisar_en: tuple[str, ...] = ()
    campos_equipo: tuple[Campo, ...] = field(default_factory=tuple)
    campos_orden: tuple[Campo, ...] = field(default_factory=tuple)

    @property
    def campo_identificador(self) -> Campo | None:
        return next((c for c in self.campos_equipo if c.es_identificador), None)

    def limpiar_datos(self, campos: tuple[Campo, ...], valores: dict) -> dict[str, str]:
        errores, datos = [], {}
        for campo in campos:
            try:
                datos[campo.clave] = campo.limpiar(valores.get(campo.clave))
            except ValueError as e:
                errores.append(str(e))
        if errores:
            raise ValueError(". ".join(errores))
        return datos

    def describir_equipo(self, datos: dict) -> str:
        """'Ford Fiesta (AB123CD)': los campos obligatorios no identificadores + el identificador."""
        partes = [datos.get(c.clave, "") for c in self.campos_equipo if c.obligatorio and not c.es_identificador]
        texto = " ".join(p for p in partes if p) or self.nombre_equipo
        ident = self.campo_identificador
        if ident and datos.get(ident.clave):
            texto += f" ({datos[ident.clave]})"
        return texto


def _campos(lista, nombre: str) -> tuple[Campo, ...]:
    if not isinstance(lista, list):
        raise ErrorNegocio(f"{nombre} tiene que ser una lista")
    campos, claves = [], set()
    for c in lista:
        clave = str(c.get("clave", ""))
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,29}", clave) or clave in claves:
            raise ErrorNegocio(f"{nombre}: clave inválida o repetida: {clave!r}")
        claves.add(clave)
        tipo = c.get("tipo", "texto")
        if tipo not in ("texto", "numero"):
            raise ErrorNegocio(f"{nombre}.{clave}: tipo tiene que ser texto o numero")
        campos.append(Campo(clave=clave, etiqueta=str(c.get("etiqueta") or clave), obligatorio=bool(c.get("obligatorio")),
                            tipo=tipo, opciones=tuple(str(o) for o in c.get("opciones") or ()),
                            es_identificador=bool(c.get("identificador"))))
    if sum(c.es_identificador for c in campos) > 1:
        raise ErrorNegocio(f"{nombre}: solo un campo puede ser identificador")
    return tuple(campos)


def cargar(ruta: Path) -> Negocio:
    try:
        datos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ErrorNegocio(f"No existe {ruta}") from None
    except json.JSONDecodeError as e:
        raise ErrorNegocio(f"{ruta} no es un JSON válido (línea {e.lineno}): {e.msg}") from None
    if not str(datos.get("nombre", "")).strip():
        raise ErrorNegocio("negocio.json: falta 'nombre'")
    avisar = tuple(datos.get("avisar_en") or ())
    if any(e not in ESTADOS for e in avisar):
        raise ErrorNegocio(f"negocio.json: avisar_en solo acepta {', '.join(ESTADOS)}")
    try:
        iva = porcentaje(str(datos.get("iva_por_defecto", "21")))
    except ValueError:
        iva = None
    if iva not in IVAS_VALIDOS:
        raise ErrorNegocio("negocio.json: iva_por_defecto tiene que ser \"0\", \"10.5\", \"21\" o \"27\"")
    try:
        validez = int(datos.get("validez_presupuesto_dias", 7))
    except (TypeError, ValueError):
        validez = 0
    if not 1 <= validez <= 365:
        raise ErrorNegocio("negocio.json: validez_presupuesto_dias tiene que ser un número de días (1 a 365)")
    return Negocio(
        nombre=str(datos["nombre"]).strip(), direccion=str(datos.get("direccion", "")),
        telefono=str(datos.get("telefono", "")), email=str(datos.get("email", "")), cuit=str(datos.get("cuit", "")),
        nombre_equipo=str(datos.get("nombre_equipo") or "Vehículo"), iva_por_defecto=iva,
        validez_presupuesto_dias=validez,
        pie_presupuesto=str(datos.get("pie_presupuesto", "")), avisar_en=avisar,
        campos_equipo=_campos(datos.get("campos_equipo") or [], "campos_equipo"),
        campos_orden=_campos(datos.get("campos_orden") or [], "campos_orden"),
    )
