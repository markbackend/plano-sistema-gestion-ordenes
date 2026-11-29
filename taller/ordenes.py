"""Reglas del negocio: clientes, equipos/vehículos, órdenes, presupuesto, estados, link de aprobación y registro.

Todo cambio queda en la tabla `registro` (quién, cuándo, qué) dentro de la misma transacción que el cambio.
"""

import hashlib
import json
import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from .base import Base
from .formato import (IVAS_VALIDOS, NOMBRE_ESTADO, NOMBRE_TIPO_ITEM, a_texto, cantidad, cantidad_texto, de_texto,
                      email_valido, identificador, para_buscar, pesos, porcentaje, telefono_whatsapp_ar)
from .negocio import Negocio

MAX_LISTA = 50
EDITABLE = ("recibido", "en_diagnostico")          # estados en los que se puede tocar el presupuesto
# Cambios de estado permitidos con el botón genérico. 'presupuestado' sale de enviar_presupuesto() y
# 'aprobado' de la decisión del cliente (link) o de aprobar_manual().
TRANSICIONES = {
    "en_diagnostico": ("recibido", "presupuestado", "aprobado", "en_reparacion"),
    "en_reparacion": ("aprobado",),
    "listo": ("en_reparacion", "presupuestado"),   # desde presupuestado solo si el cliente rechazó
    "entregado": ("listo",),
}


class ErrorOrden(Exception):
    """Error que se le puede mostrar tal cual a la persona (no tiene datos internos)."""


class NoEncontrado(ErrorOrden):
    pass


@dataclass(frozen=True)
class Actor:
    usuario_id: int | None
    nombre: str


CLIENTE_LINK = Actor(None, "Cliente (link)")


def _sha(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()


def _like(texto: str) -> str:
    return "%" + texto.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _digitos_telefono(q: str) -> str:
    """Cifras para buscar un teléfono como lo escribe la gente ('0351 15 512-3456' -> '3515123456').
    En la base está como 549 + área + número: si se entiende como teléfono argentino se busca sin 0 ni 15."""
    digitos = re.sub(r"\D", "", q)
    try:
        normal = telefono_whatsapp_ar(q)
    except ValueError:
        return digitos
    return normal[3:] if normal.startswith("549") else normal


# Tope por ítem y por presupuesto: mil millones de pesos. Más que eso es un error de tipeo, y la suma tiene que
# entrar en un INTEGER de SQLite (8 bytes) al guardar el total aprobado.
MAX_CENTAVOS = 100_000_000_000


def _cambios(pares: list[tuple[str, str, str]]) -> str:
    """[('Km', '84300', '84500')] -> 'Km: 84300 → 84500' (solo lo que cambió; textos largos recortados)."""
    def corto(v) -> str:
        v = " ".join(str(v or "").split())
        return (v[:60] + "…") if len(v) > 60 else (v or "-")
    partes = [f"{etiqueta}: {corto(antes)} → {corto(despues)}" for etiqueta, antes, despues in pares
              if str(antes or "") != str(despues or "")]
    return "; ".join(partes) or "sin cambios"


def numero_orden(orden_id: int) -> str:
    return f"OT-{orden_id:05d}"


def calcular_totales(items: list[dict], iva: Decimal) -> dict:
    mano = repuestos = 0
    for it in items:
        sub = int((Decimal(it["cantidad"]) * it["precio"]).quantize(Decimal("1"), ROUND_HALF_UP))
        it["subtotal"] = sub
        if it["tipo"] == "mano_obra":
            mano += sub
        else:
            repuestos += sub
    neto = mano + repuestos
    monto_iva = int((Decimal(neto) * iva / 100).quantize(Decimal("1"), ROUND_HALF_UP))
    return {"mano_obra": mano, "repuestos": repuestos, "neto": neto, "iva_porcentaje": iva,
            "iva": monto_iva, "total": neto + monto_iva}


class Taller:
    def __init__(self, base: Base, negocio: Negocio, zona: ZoneInfo, link_dias: int = 14):
        self.base, self.negocio, self.zona, self.link_dias = base, negocio, zona, link_dias

    # -------------------------------------------------------------- registro (auditoría)
    @staticmethod
    def _anotar(c: sqlite3.Connection, ahora: datetime, actor: Actor, entidad: str, entidad_id: int | None,
                accion: str, detalle: str = "", orden_id: int | None = None) -> None:
        c.execute("INSERT INTO registro (fecha, usuario_id, actor, entidad, entidad_id, orden_id, accion, detalle) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                  (a_texto(ahora), actor.usuario_id, actor.nombre, entidad, entidad_id, orden_id, accion, detalle[:500]))

    def anotar(self, ahora: datetime, actor: Actor, entidad: str, entidad_id: int | None, accion: str,
               detalle: str = "") -> None:
        with self.base.conexion() as c:
            self._anotar(c, ahora, actor, entidad, entidad_id, accion, detalle)

    def registro(self, antes_de: int | None = None, limite: int = MAX_LISTA) -> list[dict]:
        limite = max(1, min(limite, 200))
        if antes_de:
            filas = self.base.todos("SELECT * FROM registro WHERE id < ? ORDER BY id DESC LIMIT ?", (antes_de, limite))
        else:
            filas = self.base.todos("SELECT * FROM registro ORDER BY id DESC LIMIT ?", (limite,))
        return [dict(f) for f in filas]

    # -------------------------------------------------------------- clientes
    def _limpiar_cliente(self, datos: dict) -> dict:
        nombre = " ".join(str(datos.get("nombre", "")).split())[:100]
        if len(nombre) < 2:
            raise ErrorOrden("Falta el nombre del cliente")
        tel_crudo = str(datos.get("telefono", "")).strip()
        try:
            telefono = telefono_whatsapp_ar(tel_crudo) if tel_crudo else ""
            email = email_valido(str(datos.get("email", "")))[:120]
        except ValueError as e:
            raise ErrorOrden(str(e)) from None
        avisos = str(datos.get("avisos") or "whatsapp")
        if avisos not in ("whatsapp", "email", "ninguno"):
            raise ErrorOrden("Forma de aviso inválida")
        if not telefono and not email:
            raise ErrorOrden("Cargá al menos un teléfono o un email para poder avisarle")
        return {"nombre": nombre, "nombre_busqueda": para_buscar(nombre), "telefono": telefono, "email": email,
                "documento": re.sub(r"[^0-9A-Za-z-]", "", str(datos.get("documento", "")))[:20],
                "notas": str(datos.get("notas", "")).strip()[:1000], "avisos": avisos}

    @staticmethod
    def _controlar_duplicado(c, d: dict, cliente_id: int | None = None) -> None:
        """El mismo cliente cargado dos veces (mismo teléfono o email) termina con avisos e historial partidos."""
        for campo, nombre in (("telefono", "teléfono"), ("email", "email")):
            if d[campo]:
                otro = c.execute(f"SELECT id, nombre FROM clientes WHERE {campo} = ? AND id <> ?",
                                 (d[campo], cliente_id or 0)).fetchone()
                if otro:
                    raise ErrorOrden(f"Ya hay un cliente con ese {nombre}: {otro['nombre']}. "
                                     "Buscalo en Clientes y abrí la orden desde su ficha")

    def crear_cliente(self, datos: dict, actor: Actor, ahora: datetime, c: sqlite3.Connection | None = None) -> int:
        d = self._limpiar_cliente(datos)
        if c is None:
            with self.base.transaccion() as cx:
                return self.crear_cliente(datos, actor, ahora, cx)
        self._controlar_duplicado(c, d)
        sql = ("INSERT INTO clientes (nombre, nombre_busqueda, telefono, email, documento, notas, avisos, creado) "
               "VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
        valores = (d["nombre"], d["nombre_busqueda"], d["telefono"], d["email"], d["documento"], d["notas"],
                   d["avisos"], a_texto(ahora))
        cliente_id = c.execute(sql, valores).lastrowid
        self._anotar(c, ahora, actor, "cliente", cliente_id, "creó el cliente", d["nombre"])
        return cliente_id

    def editar_cliente(self, cliente_id: int, datos: dict, actor: Actor, ahora: datetime) -> None:
        d = self._limpiar_cliente(datos)
        with self.base.transaccion() as c:
            viejo = c.execute("SELECT * FROM clientes WHERE id = ?", (cliente_id,)).fetchone()
            if not viejo:
                raise NoEncontrado("No existe ese cliente")
            self._controlar_duplicado(c, d, cliente_id)
            cambios = [f"{k}: {viejo[k] or '-'} → {d[k] or '-'}" for k in ("nombre", "telefono", "email", "documento", "avisos")
                       if str(viejo[k]) != str(d[k])]
            c.execute("UPDATE clientes SET nombre=?, nombre_busqueda=?, telefono=?, email=?, documento=?, notas=?, avisos=? "
                      "WHERE id = ?", (d["nombre"], d["nombre_busqueda"], d["telefono"], d["email"], d["documento"],
                                       d["notas"], d["avisos"], cliente_id))
            self._anotar(c, ahora, actor, "cliente", cliente_id, "editó el cliente", "; ".join(cambios) or "sin cambios")

    def cliente(self, cliente_id: int) -> dict:
        fila = self.base.uno("SELECT * FROM clientes WHERE id = ?", (cliente_id,))
        if not fila:
            raise NoEncontrado("No existe ese cliente")
        return dict(fila)

    def buscar_clientes(self, q: str = "", limite: int = MAX_LISTA) -> list[dict]:
        limite = max(1, min(limite, MAX_LISTA))
        q = q.strip()[:60]
        if not q:
            filas = self.base.todos("SELECT * FROM clientes ORDER BY id DESC LIMIT ?", (limite,))
        else:
            digitos = _digitos_telefono(q)
            filas = self.base.todos(
                "SELECT DISTINCT cl.* FROM clientes cl LEFT JOIN equipos e ON e.cliente_id = cl.id "
                "WHERE cl.nombre_busqueda LIKE ? ESCAPE '\\' OR (? <> '' AND cl.telefono LIKE ? ESCAPE '\\') "
                "OR (? <> '' AND e.identificador LIKE ? ESCAPE '\\') OR cl.email LIKE ? ESCAPE '\\' "
                "ORDER BY cl.id DESC LIMIT ?",
                (_like(para_buscar(q)), digitos if len(digitos) >= 4 else "", _like(digitos),
                 identificador(q), _like(identificador(q)), _like(q.lower()), limite))
        return [dict(f) for f in filas]

    # -------------------------------------------------------------- equipos / vehículos
    def _equipo_dict(self, fila) -> dict:
        datos = json.loads(fila["datos"])
        return {**dict(fila), "datos": datos, "texto": self.negocio.describir_equipo(datos)}

    def crear_equipo(self, cliente_id: int, valores: dict, actor: Actor, ahora: datetime,
                     c: sqlite3.Connection | None = None) -> int:
        try:
            datos = self.negocio.limpiar_datos(self.negocio.campos_equipo, valores)
        except ValueError as e:
            raise ErrorOrden(str(e)) from None
        ident_campo = self.negocio.campo_identificador
        ident = datos.get(ident_campo.clave, "") if ident_campo else ""
        if c is None:
            with self.base.transaccion() as cx:
                return self.crear_equipo(cliente_id, valores, actor, ahora, cx)
        if not c.execute("SELECT 1 FROM clientes WHERE id = ?", (cliente_id,)).fetchone():
            raise NoEncontrado("No existe ese cliente")
        if ident:
            otro = c.execute("SELECT e.id, cl.nombre FROM equipos e JOIN clientes cl ON cl.id = e.cliente_id "
                             "WHERE e.identificador = ?", (ident,)).fetchone()
            if otro:
                raise ErrorOrden(f"{ident_campo.etiqueta} {ident} ya está cargada (cliente: {otro['nombre']})")
        equipo_id = c.execute("INSERT INTO equipos (cliente_id, identificador, datos, creado) VALUES (?, ?, ?, ?)",
                              (cliente_id, ident, json.dumps(datos, ensure_ascii=False), a_texto(ahora))).lastrowid
        self._anotar(c, ahora, actor, "equipo", equipo_id, f"cargó {self.negocio.nombre_equipo.lower()}",
                     self.negocio.describir_equipo(datos))
        return equipo_id

    def editar_equipo(self, equipo_id: int, valores: dict, actor: Actor, ahora: datetime) -> None:
        try:
            datos = self.negocio.limpiar_datos(self.negocio.campos_equipo, valores)
        except ValueError as e:
            raise ErrorOrden(str(e)) from None
        ident_campo = self.negocio.campo_identificador
        ident = datos.get(ident_campo.clave, "") if ident_campo else ""
        with self.base.transaccion() as c:
            viejo = c.execute("SELECT datos FROM equipos WHERE id = ?", (equipo_id,)).fetchone()
            if not viejo:
                raise NoEncontrado("No existe ese equipo")
            if ident and c.execute("SELECT 1 FROM equipos WHERE identificador = ? AND id <> ?", (ident, equipo_id)).fetchone():
                raise ErrorOrden(f"{ident_campo.etiqueta} {ident} ya está cargada en otro {self.negocio.nombre_equipo.lower()}")
            datos_viejos = json.loads(viejo["datos"])
            c.execute("UPDATE equipos SET identificador = ?, datos = ? WHERE id = ?",
                      (ident, json.dumps(datos, ensure_ascii=False), equipo_id))
            cambios = _cambios([(c_.etiqueta, datos_viejos.get(c_.clave, ""), datos[c_.clave])
                                for c_ in self.negocio.campos_equipo])
            self._anotar(c, ahora, actor, "equipo", equipo_id, f"editó {self.negocio.nombre_equipo.lower()}",
                         f"{self.negocio.describir_equipo(datos)}. {cambios}")

    def equipo(self, equipo_id: int) -> dict:
        fila = self.base.uno("SELECT * FROM equipos WHERE id = ?", (equipo_id,))
        if not fila:
            raise NoEncontrado("No existe ese equipo")
        return self._equipo_dict(fila)

    def equipos_de(self, cliente_id: int) -> list[dict]:
        return [self._equipo_dict(f) for f in
                self.base.todos("SELECT * FROM equipos WHERE cliente_id = ? ORDER BY id", (cliente_id,))]

    # -------------------------------------------------------------- órdenes
    def crear_orden(self, equipo_id: int, falla: str, observaciones: str, valores: dict, actor: Actor,
                    ahora: datetime, c: sqlite3.Connection | None = None) -> int:
        falla = str(falla).strip()[:2000]
        if len(falla) < 3:
            raise ErrorOrden("Contá qué problema trae (falla reportada por el cliente)")
        try:
            datos = self.negocio.limpiar_datos(self.negocio.campos_orden, valores)
        except ValueError as e:
            raise ErrorOrden(str(e)) from None
        if c is None:
            with self.base.transaccion() as cx:
                return self.crear_orden(equipo_id, falla, observaciones, valores, actor, ahora, cx)
        eq = c.execute("SELECT cliente_id FROM equipos WHERE id = ?", (equipo_id,)).fetchone()
        if not eq:
            raise NoEncontrado("No existe ese equipo")
        abierta = c.execute("SELECT id FROM ordenes WHERE equipo_id = ? AND estado <> 'entregado'", (equipo_id,)).fetchone()
        if abierta:
            raise ErrorOrden(f"Ya tiene una orden abierta: {numero_orden(abierta['id'])}")
        orden_id = c.execute(
            "INSERT INTO ordenes (equipo_id, cliente_id, estado, falla, observaciones, datos, iva, creada, actualizada, "
            "creada_por) VALUES (?, ?, 'recibido', ?, ?, ?, ?, ?, ?, ?)",
            (equipo_id, eq["cliente_id"], falla, str(observaciones).strip()[:2000], json.dumps(datos, ensure_ascii=False),
             str(self.negocio.iva_por_defecto), a_texto(ahora), a_texto(ahora), actor.usuario_id)).lastrowid
        self._anotar(c, ahora, actor, "orden", orden_id, "abrió la orden", f"Falla: {falla[:200]}", orden_id)
        return orden_id

    def ingreso_rapido(self, cliente: dict, equipo: dict, falla: str, observaciones: str, valores: dict,
                       actor: Actor, ahora: datetime, cliente_id: int | None = None) -> int:
        """Cliente nuevo (o existente) + vehículo nuevo + orden en una sola transacción: o queda todo o nada."""
        with self.base.transaccion() as c:
            if cliente_id is None:
                cliente_id = self.crear_cliente(cliente, actor, ahora, c)
            equipo_id = self.crear_equipo(cliente_id, equipo, actor, ahora, c)
            return self.crear_orden(equipo_id, falla, observaciones, valores, actor, ahora, c)

    def _items(self, c, orden_id: int) -> list[dict]:
        return [dict(f) for f in c.execute("SELECT * FROM items WHERE orden_id = ? ORDER BY tipo, id", (orden_id,))]

    def orden(self, orden_id: int) -> dict:
        with self.base.conexion() as c:
            fila = c.execute("SELECT * FROM ordenes WHERE id = ?", (orden_id,)).fetchone()
            if not fila:
                raise NoEncontrado("No existe esa orden")
            o = dict(fila)
            o["datos"] = json.loads(o["datos"])
            o["cliente"] = dict(c.execute("SELECT * FROM clientes WHERE id = ?", (o["cliente_id"],)).fetchone())
            o["equipo"] = self._equipo_dict(c.execute("SELECT * FROM equipos WHERE id = ?", (o["equipo_id"],)).fetchone())
            o["items"] = self._items(c, orden_id)
            o["fotos"] = [dict(f) for f in c.execute("SELECT * FROM fotos WHERE orden_id = ? ORDER BY id", (orden_id,))]
            o["historial"] = [dict(f) for f in c.execute(
                "SELECT * FROM registro WHERE orden_id = ? ORDER BY id DESC LIMIT 200", (orden_id,))]
            o["avisos"] = [dict(f) for f in c.execute(
                "SELECT * FROM avisos WHERE orden_id = ? ORDER BY id DESC LIMIT 100", (orden_id,))]
        o["numero"] = numero_orden(orden_id)
        o["equipo_texto"] = o["equipo"]["texto"]
        o["totales"] = calcular_totales(o["items"], Decimal(o["iva"]))
        o["editable"] = o["estado"] in EDITABLE
        return o

    def buscar_ordenes(self, q: str = "", estado: str = "", antes_de: int | None = None,
                       limite: int = MAX_LISTA, desde: str | None = None, hasta: str | None = None,
                       cliente_id: int | None = None) -> list[dict]:
        """Busca por número de orden, patente/identificador, nombre o teléfono. Orden estable: id descendente."""
        limite = max(1, min(limite, 5000))
        condiciones, parametros = [], []
        if cliente_id:
            condiciones.append("o.cliente_id = ?")
            parametros.append(cliente_id)
        q = q.strip()[:60]
        if q:
            digitos = _digitos_telefono(q)
            partes = ["cl.nombre_busqueda LIKE ? ESCAPE '\\'"]
            parametros.append(_like(para_buscar(q)))
            ident = identificador(q)
            if ident:
                partes.append("e.identificador LIKE ? ESCAPE '\\'")
                parametros.append(_like(ident))
            if len(digitos) >= 4:
                partes.append("cl.telefono LIKE ? ESCAPE '\\'")
                parametros.append(_like(digitos))
            m = re.fullmatch(r"(?i)(?:ot-?)?0*(\d{1,9})", q)
            if m:
                partes.append("o.id = ?")
                parametros.append(int(m.group(1)))
            condiciones.append("(" + " OR ".join(partes) + ")")
        if estado == "abiertas":
            condiciones.append("o.estado <> 'entregado'")
        elif estado:
            condiciones.append("o.estado = ?")
            parametros.append(estado)
        if antes_de:
            condiciones.append("o.id < ?")
            parametros.append(antes_de)
        if desde:
            condiciones.append("o.creada >= ?")
            parametros.append(desde)
        if hasta:
            condiciones.append("o.creada < ?")
            parametros.append(hasta)
        where = ("WHERE " + " AND ".join(condiciones)) if condiciones else ""
        filas = self.base.todos(
            "SELECT o.*, cl.nombre AS cliente_nombre, cl.telefono AS cliente_telefono, cl.email AS cliente_email, "
            "e.datos AS equipo_datos, e.identificador AS equipo_identificador "
            f"FROM ordenes o JOIN clientes cl ON cl.id = o.cliente_id JOIN equipos e ON e.id = o.equipo_id {where} "
            "ORDER BY o.id DESC LIMIT ?", (*parametros, limite))
        # Ítems de todas las órdenes de la página en una sola consulta (sin N+1), totales con Decimal.
        items: dict[int, list[dict]] = {}
        ids = [f["id"] for f in filas]
        for i in range(0, len(ids), 500):
            tramo = ids[i:i + 500]
            for it in self.base.todos(f"SELECT * FROM items WHERE orden_id IN ({','.join('?' * len(tramo))})", tuple(tramo)):
                items.setdefault(it["orden_id"], []).append(dict(it))
        salida = []
        for f in filas:
            d = dict(f)
            d["numero"] = numero_orden(d["id"])
            d["equipo_texto"] = self.negocio.describir_equipo(json.loads(d.pop("equipo_datos")))
            d["datos"] = json.loads(d["datos"])
            d["items"] = items.get(d["id"], [])
            d["totales"] = calcular_totales(d["items"], Decimal(d["iva"]))
            salida.append(d)
        return salida

    def total_de(self, orden_id: int) -> dict:
        with self.base.conexion() as c:
            fila = c.execute("SELECT iva FROM ordenes WHERE id = ?", (orden_id,)).fetchone()
            if not fila:
                raise NoEncontrado("No existe esa orden")
            return calcular_totales(self._items(c, orden_id), Decimal(fila["iva"]))

    def editar_orden(self, orden_id: int, falla: str, observaciones: str, diagnostico: str, valores: dict,
                     actor: Actor, ahora: datetime) -> None:
        falla = str(falla).strip()[:2000]
        if len(falla) < 3:
            raise ErrorOrden("La falla reportada no puede quedar vacía")
        try:
            datos = self.negocio.limpiar_datos(self.negocio.campos_orden, valores)
        except ValueError as e:
            raise ErrorOrden(str(e)) from None
        observaciones, diagnostico = str(observaciones).strip()[:2000], str(diagnostico).strip()[:4000]
        with self.base.transaccion() as c:
            viejo = c.execute("SELECT * FROM ordenes WHERE id = ?", (orden_id,)).fetchone()
            if not viejo:
                raise NoEncontrado("No existe esa orden")
            datos_viejos = json.loads(viejo["datos"])
            pares = [("Falla", viejo["falla"], falla), ("Estado al recibirlo", viejo["observaciones"], observaciones),
                     ("Diagnóstico", viejo["diagnostico"], diagnostico)]
            pares += [(c_.etiqueta, datos_viejos.get(c_.clave, ""), datos[c_.clave]) for c_ in self.negocio.campos_orden]
            c.execute("UPDATE ordenes SET falla=?, observaciones=?, diagnostico=?, datos=?, actualizada=? WHERE id=?",
                      (falla, observaciones, diagnostico, json.dumps(datos, ensure_ascii=False), a_texto(ahora), orden_id))
            self._anotar(c, ahora, actor, "orden", orden_id, "editó los datos de la orden", _cambios(pares), orden_id)

    # -------------------------------------------------------------- presupuesto
    def _orden_editable(self, c, orden_id: int):
        fila = c.execute("SELECT estado, iva FROM ordenes WHERE id = ?", (orden_id,)).fetchone()
        if not fila:
            raise NoEncontrado("No existe esa orden")
        if fila["estado"] not in EDITABLE:
            raise ErrorOrden("El presupuesto ya se envió: para cambiarlo, volvé la orden a 'En diagnóstico'")
        return fila

    def agregar_item(self, orden_id: int, tipo: str, descripcion: str, cant: str, precio_centavos: int,
                     actor: Actor, ahora: datetime) -> int:
        if tipo not in NOMBRE_TIPO_ITEM:
            raise ErrorOrden("Tipo de ítem inválido")
        descripcion = " ".join(str(descripcion).split())[:200]
        if len(descripcion) < 2:
            raise ErrorOrden("Falta la descripción del ítem")
        try:
            cant_dec = cantidad(cant)
        except ValueError as e:
            raise ErrorOrden(str(e)) from None
        if precio_centavos < 0:
            raise ErrorOrden("El precio no puede ser negativo")
        if cant_dec * precio_centavos > MAX_CENTAVOS:
            raise ErrorOrden("El subtotal del ítem es demasiado grande: revisá la cantidad y el precio")
        with self.base.transaccion() as c:
            fila = self._orden_editable(c, orden_id)
            if c.execute("SELECT COUNT(*) FROM items WHERE orden_id = ?", (orden_id,)).fetchone()[0] >= 100:
                raise ErrorOrden("Máximo 100 ítems por presupuesto")
            previos = calcular_totales(self._items(c, orden_id), Decimal(fila["iva"]))["neto"]
            if previos + cant_dec * precio_centavos > MAX_CENTAVOS:
                raise ErrorOrden("El total del presupuesto es demasiado grande: revisá cantidades y precios")
            item_id = c.execute("INSERT INTO items (orden_id, tipo, descripcion, cantidad, precio) VALUES (?, ?, ?, ?, ?)",
                                (orden_id, tipo, descripcion, str(cant_dec), precio_centavos)).lastrowid
            c.execute("UPDATE ordenes SET actualizada = ? WHERE id = ?", (a_texto(ahora), orden_id))
            self._anotar(c, ahora, actor, "orden", orden_id, "agregó un ítem",
                         f"{NOMBRE_TIPO_ITEM[tipo]}: {descripcion} x {cantidad_texto(cant_dec)} a {pesos(precio_centavos)}",
                         orden_id)
            return item_id

    def quitar_item(self, orden_id: int, item_id: int, actor: Actor, ahora: datetime) -> None:
        with self.base.transaccion() as c:
            self._orden_editable(c, orden_id)
            item = c.execute("SELECT * FROM items WHERE id = ? AND orden_id = ?", (item_id, orden_id)).fetchone()
            if not item:
                raise NoEncontrado("Ese ítem no es de esta orden")
            c.execute("DELETE FROM items WHERE id = ?", (item_id,))
            self._anotar(c, ahora, actor, "orden", orden_id, "quitó un ítem", item["descripcion"], orden_id)

    def cambiar_iva(self, orden_id: int, iva: str, actor: Actor, ahora: datetime) -> None:
        try:
            valor = porcentaje(iva)
        except ValueError:
            raise ErrorOrden("IVA inválido") from None
        if valor not in IVAS_VALIDOS:
            raise ErrorOrden("IVA: 0, 10,5, 21 o 27 %")
        with self.base.transaccion() as c:
            self._orden_editable(c, orden_id)
            c.execute("UPDATE ordenes SET iva = ?, actualizada = ? WHERE id = ?", (str(valor), a_texto(ahora), orden_id))
            self._anotar(c, ahora, actor, "orden", orden_id, "cambió el IVA",
                         "sin IVA" if not valor else f"{cantidad_texto(valor)} %", orden_id)

    def enviar_presupuesto(self, orden_id: int, actor: Actor, ahora: datetime) -> str:
        """Pasa a 'presupuestado', congela el presupuesto y crea el link único. Devuelve el token (no se guarda)."""
        token = secrets.token_urlsafe(24)
        with self.base.transaccion() as c:
            fila = c.execute("SELECT estado FROM ordenes WHERE id = ?", (orden_id,)).fetchone()
            if not fila:
                raise NoEncontrado("No existe esa orden")
            reenvio = fila["estado"] == "presupuestado"
            if fila["estado"] not in ("en_diagnostico", "presupuestado"):
                raise ErrorOrden("El presupuesto se envía desde 'En diagnóstico'")
            if reenvio and c.execute("SELECT decision FROM ordenes WHERE id = ?", (orden_id,)).fetchone()[0] != "pendiente":
                raise ErrorOrden("El cliente ya respondió este presupuesto")
            if not c.execute("SELECT 1 FROM items WHERE orden_id = ?", (orden_id,)).fetchone():
                raise ErrorOrden("Agregá al menos un ítem al presupuesto antes de enviarlo")
            # El link no puede durar más que la validez del presupuesto que dice el PDF: si no, el cliente
            # aprobaría a un precio que el taller ya no garantiza.
            vence = ahora + timedelta(days=min(self.link_dias, self.negocio.validez_presupuesto_dias))
            c.execute("UPDATE ordenes SET estado='presupuestado', token_hash=?, token_vence=?, presupuesto_enviado=?, "
                      "decision='pendiente', decision_fecha=NULL, decision_comentario='', total_aprobado=NULL, "
                      "actualizada=? WHERE id=?", (_sha(token), a_texto(vence), a_texto(ahora), a_texto(ahora), orden_id))
            total = calcular_totales(self._items(c, orden_id), Decimal(
                c.execute("SELECT iva FROM ordenes WHERE id = ?", (orden_id,)).fetchone()[0]))["total"]
            if reenvio:
                self._anotar(c, ahora, actor, "orden", orden_id, "generó un link nuevo",
                             "el link anterior dejó de funcionar", orden_id)
            else:
                self._anotar(c, ahora, actor, "orden", orden_id, "envió el presupuesto",
                             f"Estado: En diagnóstico → Presupuestado. Total {pesos(total)}", orden_id)
        return token

    def orden_por_token(self, token: str, ahora: datetime) -> dict | None:
        if not token or len(token) > 64 or not re.fullmatch(r"[A-Za-z0-9_-]+", token):
            return None
        fila = self.base.uno("SELECT id, token_vence FROM ordenes WHERE token_hash = ?", (_sha(token),))
        if not fila:
            return None
        o = self.orden(fila["id"])
        o["link_vencido"] = de_texto(fila["token_vence"]) < ahora
        return o

    def decision_cliente(self, token: str, aprobar: bool, comentario: str, ahora: datetime) -> dict:
        comentario = " ".join(str(comentario).split())[:500]
        with self.base.transaccion() as c:
            fila = c.execute("SELECT * FROM ordenes WHERE token_hash = ?", (_sha(token),)).fetchone()
            if not fila:
                raise NoEncontrado("Este link no es válido o ya fue reemplazado por uno nuevo")
            if fila["decision"] != "pendiente" or fila["estado"] != "presupuestado":
                raise ErrorOrden("Este presupuesto ya fue respondido")
            if de_texto(fila["token_vence"]) < ahora:
                raise ErrorOrden("El link venció: pedile al taller que te mande uno nuevo")
            total = calcular_totales(self._items(c, fila["id"]), Decimal(fila["iva"]))["total"]
            if aprobar:
                c.execute("UPDATE ordenes SET estado='aprobado', decision='aprobado', decision_fecha=?, "
                          "decision_comentario=?, total_aprobado=?, actualizada=? WHERE id=?",
                          (a_texto(ahora), comentario, total, a_texto(ahora), fila["id"]))
                self._anotar(c, ahora, CLIENTE_LINK, "orden", fila["id"], "aprobó el presupuesto",
                             f"Estado: Presupuestado → Aprobado. Total {pesos(total)}"
                             + (f". Comentario: {comentario}" if comentario else ""), fila["id"])
            else:
                c.execute("UPDATE ordenes SET decision='rechazado', decision_fecha=?, decision_comentario=?, "
                          "actualizada=? WHERE id=?", (a_texto(ahora), comentario, a_texto(ahora), fila["id"]))
                self._anotar(c, ahora, CLIENTE_LINK, "orden", fila["id"], "rechazó el presupuesto",
                             comentario or "sin comentario", fila["id"])
        return {"orden_id": fila["id"], "aprobado": aprobar}

    def aprobar_manual(self, orden_id: int, actor: Actor, ahora: datetime, como: str = "por teléfono") -> None:
        """El cliente aprobó por teléfono o en persona: lo registra quien atendió."""
        with self.base.transaccion() as c:
            fila = c.execute("SELECT * FROM ordenes WHERE id = ?", (orden_id,)).fetchone()
            if not fila:
                raise NoEncontrado("No existe esa orden")
            if fila["estado"] != "presupuestado":
                raise ErrorOrden("Solo se aprueba un presupuesto enviado")
            total = calcular_totales(self._items(c, orden_id), Decimal(fila["iva"]))["total"]
            c.execute("UPDATE ordenes SET estado='aprobado', decision='aprobado', decision_fecha=?, "
                      "decision_comentario=?, total_aprobado=?, actualizada=? WHERE id=?",
                      (a_texto(ahora), f"Aprobado {como}"[:100], total, a_texto(ahora), orden_id))
            self._anotar(c, ahora, actor, "orden", orden_id, f"registró la aprobación {como}"[:100],
                         f"Estado: Presupuestado → Aprobado. Total {pesos(total)}", orden_id)

    # -------------------------------------------------------------- estados
    def cambiar_estado(self, orden_id: int, nuevo: str, actor: Actor, ahora: datetime, nota: str = "") -> str:
        """Cambia el estado si la transición es válida. Devuelve el estado anterior."""
        if nuevo not in TRANSICIONES:
            raise ErrorOrden("Ese cambio de estado no se hace con este botón")
        nota = " ".join(str(nota).split())[:300]
        with self.base.transaccion() as c:
            fila = c.execute("SELECT estado, decision FROM ordenes WHERE id = ?", (orden_id,)).fetchone()
            if not fila:
                raise NoEncontrado("No existe esa orden")
            anterior = fila["estado"]
            if anterior not in TRANSICIONES[nuevo]:
                raise ErrorOrden(f"No se puede pasar de '{NOMBRE_ESTADO[anterior]}' a '{NOMBRE_ESTADO[nuevo]}' "
                                 "(puede que otra persona la haya cambiado recién: recargá la página)")
            if nuevo == "listo" and anterior == "presupuestado" and fila["decision"] != "rechazado":
                raise ErrorOrden("Solo se devuelve sin reparar si el cliente rechazó el presupuesto")
            extra = ""
            if nuevo == "en_diagnostico" and anterior != "recibido":
                # Rehacer el presupuesto: el link viejo deja de servir y hay que volver a pedir aprobación.
                c.execute("UPDATE ordenes SET token_hash=NULL, token_vence=NULL, decision='', decision_fecha=NULL, "
                          "decision_comentario='', total_aprobado=NULL WHERE id=?", (orden_id,))
                extra = " (presupuesto anulado para rehacerlo)"
            entregada = a_texto(ahora) if nuevo == "entregado" else None
            c.execute("UPDATE ordenes SET estado=?, actualizada=?, entregada=COALESCE(?, entregada) WHERE id=? AND estado=?",
                      (nuevo, a_texto(ahora), entregada, orden_id, anterior))
            detalle = f"Estado: {NOMBRE_ESTADO[anterior]} → {NOMBRE_ESTADO[nuevo]}{extra}"
            if nuevo == "listo" and anterior == "presupuestado":
                detalle += " (sin reparar: el cliente rechazó el presupuesto)"
            if nota:
                detalle += f". Nota: {nota}"
            self._anotar(c, ahora, actor, "orden", orden_id, "cambió el estado", detalle, orden_id)
        return anterior

    # -------------------------------------------------------------- tablero del día
    def rango_dia(self, dia: date) -> tuple[str, str]:
        inicio = datetime(dia.year, dia.month, dia.day, tzinfo=self.zona)
        return a_texto(inicio), a_texto(inicio + timedelta(days=1))

    def tablero(self, ahora: datetime) -> dict:
        hoy = ahora.astimezone(self.zona).date()
        desde, hasta = self.rango_dia(hoy)
        inicio_mes = a_texto(datetime(hoy.year, hoy.month, 1, tzinfo=self.zona))
        conteo = {f["estado"]: f["n"] for f in self.base.todos(
            "SELECT estado, COUNT(*) AS n FROM ordenes WHERE estado <> 'entregado' GROUP BY estado")}
        aprobado_mes = self.base.uno(
            "SELECT COALESCE(SUM(total_aprobado), 0) AS t, COUNT(*) AS n FROM ordenes "
            "WHERE decision = 'aprobado' AND decision_fecha >= ?", (inicio_mes,))
        entregadas_hoy = self.base.uno(
            "SELECT COUNT(*) AS n FROM ordenes WHERE estado = 'entregado' AND entregada >= ? AND entregada < ?",
            (desde, hasta))["n"]
        todas = self.buscar_ordenes(estado="abiertas", limite=500)
        return {
            "hoy": hoy, "conteo": conteo, "abiertas": sum(conteo.values()), "entregadas_hoy": entregadas_hoy,
            "aprobado_mes": aprobado_mes["t"], "aprobadas_mes": aprobado_mes["n"],
            "ingresaron_hoy": [o for o in todas if desde <= o["creada"] < hasta],
            "esperando": [o for o in todas if o["estado"] == "presupuestado" and o["decision"] == "pendiente"],
            "rechazados": [o for o in todas if o["estado"] == "presupuestado" and o["decision"] == "rechazado"],
            "para_empezar": [o for o in todas if o["estado"] == "aprobado"],
            "sin_presupuesto": [o for o in todas if o["estado"] in ("recibido", "en_diagnostico")],
            "en_reparacion": [o for o in todas if o["estado"] == "en_reparacion"],
            "listos": [o for o in todas if o["estado"] == "listo"],
        }
