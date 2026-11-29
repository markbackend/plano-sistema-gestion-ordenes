"""Avisos al cliente por WhatsApp (plantillas de la Cloud API de Meta) o email, con versiones falsas.

Cada aviso queda en la tabla `avisos`: primero como 'enviando', después 'enviado' / 'simulado' / 'error'. Si el
proceso se corta justo después de que Meta aceptó el mensaje, queda 'enviando' y el panel lo muestra como
"sin confirmar" (no se pierde ni se reenvía solo: regla 17 de la guía).
"""

import logging
import random
import smtplib
import ssl
import time
from dataclasses import dataclass, field
from email.message import EmailMessage

import httpx

from .base import Base
from .config import Config
from .formato import NOMBRE_ESTADO, a_texto, ahora_utc, numero_ar
from .negocio import Negocio

log = logging.getLogger("taller.avisos")

# Cómo se nombra cada estado dentro de la frase "tu <equipo>, orden N, ahora está: <frase>."
FRASE_ESTADO = {
    "recibido": "recibido en el taller",
    "en_diagnostico": "en diagnóstico",
    "aprobado": "con el presupuesto aprobado, esperando turno de reparación",
    "en_reparacion": "en reparación",
    "listo": "listo para retirar",
    "entregado": "entregado",
}
REINTENTABLES = {429, 500, 502, 503, 504}


class ErrorEnvio(Exception):
    def __init__(self, mensaje: str, status: int | None = None, codigo: int | None = None):
        super().__init__(mensaje)
        self.status, self.codigo = status, codigo


@dataclass(frozen=True)
class Plantilla:
    para: str
    nombre: str
    idioma: str
    parametros: tuple[str, ...] = ()
    parametro_boton: str | None = None   # variable del botón URL (va al final de la URL de la plantilla)


def cuerpo_plantilla(p: Plantilla) -> dict:
    """JSON exacto para POST /{phone_number_id}/messages (ver APRENDIZAJE.md)."""
    componentes = []
    if p.parametros:
        # Meta rechaza parámetros vacíos o con saltos de línea / tabs / muchos espacios seguidos.
        componentes.append({"type": "body", "parameters": [
            {"type": "text", "text": " ".join(str(x).split())[:200] or "-"} for x in p.parametros]})
    if p.parametro_boton:
        componentes.append({"type": "button", "sub_type": "url", "index": "0",
                            "parameters": [{"type": "text", "text": p.parametro_boton}]})
    plantilla: dict = {"name": p.nombre, "language": {"code": p.idioma}}
    if componentes:
        plantilla["components"] = componentes
    return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": p.para,
            "type": "template", "template": plantilla}


class WhatsAppCloud:
    """Envía plantillas con timeout, un solo cliente HTTP y reintentos (429/5xx) con backoff + jitter."""

    def __init__(self, token: str, phone_number_id: str, api_version: str = "v27.0",
                 graph_url: str = "https://graph.facebook.com", http: httpx.Client | None = None,
                 intentos: int = 3, dormir=time.sleep):
        self.url = f"{graph_url.rstrip('/')}/{api_version}/{phone_number_id}/messages"
        self.http = http or httpx.Client(timeout=httpx.Timeout(15, connect=5))
        self.encabezados = {"Authorization": f"Bearer {token}"}
        self.intentos, self.dormir = intentos, dormir

    def enviar(self, p: Plantilla) -> str | None:
        cuerpo = cuerpo_plantilla(p)
        for intento in range(self.intentos):
            ultimo = intento == self.intentos - 1
            try:
                r = self.http.post(self.url, json=cuerpo, headers=self.encabezados)
            except (httpx.TimeoutException, httpx.NetworkError) as e:
                log.warning("Error de red con WhatsApp (intento %d): %s", intento + 1, e)
                if ultimo:
                    raise ErrorEnvio("Sin conexión con WhatsApp") from e
                self.dormir(random.uniform(0, min(8.0, 0.5 * 2 ** intento)))
                continue
            if r.status_code < 400:
                try:
                    return ((r.json().get("messages") or [{}])[0]).get("id")
                except ValueError:
                    return None
            codigo, detalle = None, r.text[:300]
            try:
                error = r.json().get("error") or {}
                codigo, detalle = error.get("code"), error.get("message") or detalle
            except ValueError:
                pass
            log.warning("WhatsApp respondió %s (código %s): %s", r.status_code, codigo, detalle)
            if r.status_code not in REINTENTABLES or ultimo:
                raise ErrorEnvio(f"WhatsApp rechazó el mensaje ({r.status_code}, código {codigo})", r.status_code, codigo)
            espera = r.headers.get("Retry-After", "")
            self.dormir(min(float(espera), 30.0) if espera.isdigit() else random.uniform(0, min(8.0, 0.5 * 2 ** intento)))
        return None


class WhatsAppFalso:
    """Misma interfaz: no envía nada, guarda lo que habría mandado. `fallar` simula un error de Meta."""

    def __init__(self):
        self.enviados: list[Plantilla] = []
        self.fallar: ErrorEnvio | None = None

    def enviar(self, p: Plantilla) -> str:
        cuerpo_plantilla(p)
        if self.fallar:
            raise self.fallar
        self.enviados.append(p)
        return f"wamid.simulado.{len(self.enviados)}"


@dataclass(frozen=True)
class Email:
    para: str
    asunto: str
    texto: str


class EmailSMTP:
    def __init__(self, config: Config):
        self.c = config

    def enviar(self, e: Email) -> str:
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = self.c.smtp_remitente or self.c.smtp_usuario, e.para, e.asunto
        m.set_content(e.texto)
        contexto = ssl.create_default_context()
        try:
            if self.c.smtp_seguridad == "ssl":
                servidor = smtplib.SMTP_SSL(self.c.smtp_host, self.c.smtp_puerto, timeout=20, context=contexto)
            else:
                servidor = smtplib.SMTP(self.c.smtp_host, self.c.smtp_puerto, timeout=20)
            with servidor:
                if self.c.smtp_seguridad == "starttls":
                    servidor.starttls(context=contexto)
                if self.c.smtp_usuario:
                    servidor.login(self.c.smtp_usuario, self.c.smtp_clave)
                servidor.send_message(m)
        except (smtplib.SMTPException, OSError) as ex:
            raise ErrorEnvio(f"No se pudo enviar el email: {type(ex).__name__}") from ex
        return m.get("Message-ID") or ""


class EmailFalso:
    def __init__(self):
        self.enviados: list[Email] = []
        self.fallar: ErrorEnvio | None = None

    def enviar(self, e: Email) -> str:
        if self.fallar:
            raise self.fallar
        self.enviados.append(e)
        return f"email.simulado.{len(self.enviados)}"


@dataclass
class Notificador:
    base: Base
    negocio: Negocio
    config: Config
    whatsapp: object = field(default_factory=WhatsAppFalso)
    email: object = field(default_factory=EmailFalso)
    simulado: bool = True

    def debe_avisar(self, evento: str) -> bool:
        return evento in self.negocio.avisar_en

    def avisar(self, orden: dict, evento: str, token: str | None = None, enviar: bool = True) -> dict:
        """orden: dict de Taller.orden(). evento: estado nuevo. token: solo para 'presupuestado'.

        enviar=False: no manda nada (el evento no está en avisar_en), solo deja el texto con el link en la orden
        para que el taller lo copie y lo mande a mano. Cada WhatsApp se cobra: nunca mandar uno que no se pidió."""
        cliente, nombre_corto = orden["cliente"], orden["cliente"]["nombre"].split()[0]
        equipo = orden["equipo_texto"]
        numero = orden["numero"]
        link = f"{self.config.url_publica}/p/{token}" if token else ""
        if evento == "presupuestado":
            texto = (f"Hola {nombre_corto}, ya está el presupuesto de la orden {numero}: "
                     f"{numero_ar(orden['totales']['total'])} pesos. Podés verlo y aprobarlo desde este link: {link}")
            plantilla = Plantilla("", self.config.whatsapp_plantilla_presupuesto, self.config.whatsapp_idioma,
                                  (nombre_corto, numero, numero_ar(orden["totales"]["total"])), token)
            asunto = f"Presupuesto de la orden {numero} - {self.negocio.nombre}"
        else:
            frase = FRASE_ESTADO.get(evento, NOMBRE_ESTADO.get(evento, evento).lower())
            texto = (f"Hola {nombre_corto}, tu {equipo}, orden {numero}, ahora está: {frase}. "
                     "Cualquier consulta respondé este mensaje.")
            plantilla = Plantilla("", self.config.whatsapp_plantilla_estado, self.config.whatsapp_idioma,
                                  (nombre_corto, equipo, numero, frase))
            asunto = f"Orden {numero}: {NOMBRE_ESTADO.get(evento, evento)} - {self.negocio.nombre}"

        canal, destino = "", ""
        if not enviar:
            pass
        elif cliente["avisos"] == "whatsapp" and cliente["telefono"]:
            canal, destino = "whatsapp", cliente["telefono"]
        elif cliente["avisos"] in ("whatsapp", "email") and cliente["email"]:
            canal, destino = "email", cliente["email"]
        ahora = a_texto(ahora_utc())
        with self.base.conexion() as c:
            if not canal:
                estado = "sin_destino"
                if not enviar:
                    detalle = "No se envía solo (no está en avisar_en de negocio.json): mandalo a mano"
                elif cliente["avisos"] == "ninguno":
                    detalle = "El cliente no quiere avisos"
                elif cliente["avisos"] == "email":
                    detalle = "Eligió email pero no tiene email cargado"
                else:
                    detalle = "Sin teléfono ni email"
                cur = c.execute("INSERT INTO avisos (orden_id, fecha, evento, canal, destino, texto, estado, detalle) "
                                "VALUES (?, ?, ?, '-', '-', ?, ?, ?)", (orden["id"], ahora, evento, texto, estado, detalle))
                return {"id": cur.lastrowid, "estado": estado, "canal": "-", "detalle": detalle}
            cur = c.execute("INSERT INTO avisos (orden_id, fecha, evento, canal, destino, texto, estado) "
                            "VALUES (?, ?, ?, ?, ?, ?, 'enviando')", (orden["id"], ahora, evento, canal, destino, texto))
            aviso_id = cur.lastrowid
        enviador = self.whatsapp if canal == "whatsapp" else self.email
        falso = self.simulado or isinstance(enviador, (WhatsAppFalso, EmailFalso))
        try:
            if canal == "whatsapp":
                p = Plantilla(destino, plantilla.nombre, plantilla.idioma, plantilla.parametros, plantilla.parametro_boton)
                id_externo = enviador.enviar(p)
            else:
                cuerpo = f"{texto}\n\n{self.negocio.nombre}\n{self.negocio.direccion}\n{self.negocio.telefono}"
                id_externo = enviador.enviar(Email(destino, asunto, cuerpo))
            estado, detalle = ("simulado" if falso else "enviado"), ""
        except ErrorEnvio as e:
            estado, detalle, id_externo = "error", str(e), None
            log.error("Aviso %s de la orden %s falló: %s", aviso_id, orden["id"], e)
        try:
            with self.base.conexion() as c:
                c.execute("UPDATE avisos SET estado = ?, detalle = ?, id_externo = ? WHERE id = ?",
                          (estado, detalle, id_externo, aviso_id))
        except Exception:  # noqa: BLE001 - el mensaje ya salió: queda 'enviando' (sin confirmar), nunca un 500
            log.exception("Aviso %s enviado pero no se pudo guardar el resultado (%s)", aviso_id, id_externo)
        return {"id": aviso_id, "estado": estado, "canal": canal, "detalle": detalle}


def armar_notificador(base: Base, negocio: Negocio, config: Config) -> Notificador:
    if config.avisos_modo != "real":
        return Notificador(base, negocio, config, simulado=True)
    whatsapp = (WhatsAppCloud(config.whatsapp_token, config.whatsapp_phone_number_id, config.whatsapp_api_version)
                if config.whatsapp_token and config.whatsapp_phone_number_id else WhatsAppFalso())
    email = EmailSMTP(config) if config.smtp_host else EmailFalso()
    return Notificador(base, negocio, config, whatsapp, email, simulado=False)
