"""Configuración leída del .env (ver .env.example). Ninguna clave va en el código."""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent


def _entero(nombre: str, defecto: int, minimo: int = 1) -> int:
    valor = os.getenv(nombre, "").strip()
    if not valor:
        return defecto
    try:
        numero = int(valor)
    except ValueError:
        raise ValueError(f"{nombre} tiene que ser un número entero (vino {valor!r})") from None
    if numero < minimo:
        raise ValueError(f"{nombre} tiene que ser al menos {minimo}")
    return numero


def _ruta(nombre: str, defecto: str) -> Path:
    ruta = Path(os.getenv(nombre, "").strip() or defecto)
    return ruta if ruta.is_absolute() else RAIZ / ruta


@dataclass
class Config:
    url_publica: str = "http://127.0.0.1:8000"
    base_datos: Path = RAIZ / "datos" / "taller.db"
    carpeta_fotos: Path = RAIZ / "datos" / "fotos"
    negocio_archivo: Path = RAIZ / "negocio.json"
    zona_horaria: str = "America/Argentina/Buenos_Aires"
    cookie_segura: bool = False
    sesion_horas: int = 12
    link_dias: int = 14
    foto_max_mb: int = 8
    fotos_por_orden: int = 12
    dueno_usuario: str = ""
    dueno_clave: str = ""
    avisos_modo: str = "simulado"
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_api_version: str = "v27.0"
    whatsapp_idioma: str = "es_AR"
    whatsapp_plantilla_estado: str = "estado_orden"
    whatsapp_plantilla_presupuesto: str = "presupuesto_orden"
    smtp_host: str = ""
    smtp_puerto: int = 587
    smtp_usuario: str = ""
    smtp_clave: str = field(default="", repr=False)
    smtp_remitente: str = ""
    smtp_seguridad: str = "starttls"

    def problemas(self) -> list[str]:
        """Avisos de configuración incompleta (se muestran al arrancar, no frenan el sistema)."""
        lista = []
        if self.avisos_modo == "real":
            if not (self.whatsapp_token and self.whatsapp_phone_number_id) and not self.smtp_host:
                lista.append("AVISOS_MODO=real pero no hay WhatsApp ni SMTP configurado: no se enviará nada")
        if self.url_publica.startswith("http://") and "127.0.0.1" not in self.url_publica \
                and "localhost" not in self.url_publica:
            lista.append("URL_PUBLICA sin https: el link de aprobación viajaría sin cifrar")
        if not self.cookie_segura and self.url_publica.startswith("https://"):
            lista.append("Con HTTPS poner COOKIE_SEGURA=1")
        return lista


def cargar(archivo_env: str | Path | None = None) -> Config:
    load_dotenv(archivo_env or RAIZ / ".env", override=False)
    modo = os.getenv("AVISOS_MODO", "simulado").strip().lower() or "simulado"
    if modo not in ("simulado", "real"):
        raise ValueError("AVISOS_MODO tiene que ser 'simulado' o 'real'")
    seguridad = os.getenv("SMTP_SEGURIDAD", "starttls").strip().lower() or "starttls"
    if seguridad not in ("starttls", "ssl"):
        raise ValueError("SMTP_SEGURIDAD tiene que ser 'starttls' o 'ssl'")
    return Config(
        url_publica=(os.getenv("URL_PUBLICA", "").strip() or "http://127.0.0.1:8000").rstrip("/"),
        base_datos=_ruta("BASE_DATOS", "datos/taller.db"),
        carpeta_fotos=_ruta("CARPETA_FOTOS", "datos/fotos"),
        negocio_archivo=_ruta("NEGOCIO_ARCHIVO", "negocio.json"),
        zona_horaria=os.getenv("ZONA_HORARIA", "").strip() or "America/Argentina/Buenos_Aires",
        cookie_segura=os.getenv("COOKIE_SEGURA", "0").strip() in ("1", "true", "si", "sí"),
        sesion_horas=_entero("SESION_HORAS", 12),
        link_dias=_entero("LINK_DIAS", 14),
        foto_max_mb=_entero("FOTO_MAX_MB", 8),
        fotos_por_orden=_entero("FOTOS_POR_ORDEN", 12),
        dueno_usuario=os.getenv("DUENO_USUARIO", "").strip(),
        dueno_clave=os.getenv("DUENO_CLAVE", ""),
        avisos_modo=modo,
        whatsapp_token=os.getenv("WHATSAPP_TOKEN", "").strip(),
        whatsapp_phone_number_id=os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip(),
        whatsapp_api_version=os.getenv("WHATSAPP_API_VERSION", "").strip() or "v27.0",
        whatsapp_idioma=os.getenv("WHATSAPP_IDIOMA", "").strip() or "es_AR",
        whatsapp_plantilla_estado=os.getenv("WHATSAPP_PLANTILLA_ESTADO", "").strip() or "estado_orden",
        whatsapp_plantilla_presupuesto=os.getenv("WHATSAPP_PLANTILLA_PRESUPUESTO", "").strip() or "presupuesto_orden",
        smtp_host=os.getenv("SMTP_HOST", "").strip(),
        smtp_puerto=_entero("SMTP_PUERTO", 587),
        smtp_usuario=os.getenv("SMTP_USUARIO", "").strip(),
        smtp_clave=os.getenv("SMTP_CLAVE", ""),
        smtp_remitente=os.getenv("SMTP_REMITENTE", "").strip(),
        smtp_seguridad=seguridad,
    )
