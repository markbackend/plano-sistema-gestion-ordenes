"""Arma todas las piezas a partir de la configuración (lo usan el servidor, la demo y las pruebas)."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config as config_mod
from . import negocio as negocio_mod
from .avisos import Notificador, armar_notificador
from .base import Base
from .config import Config
from .formato import ahora_utc
from .fotos import Fotos
from .negocio import Negocio
from .ordenes import Taller
from .seguridad import Seguridad

log = logging.getLogger("taller")


@dataclass
class Servicios:
    config: Config
    negocio: Negocio
    base: Base
    zona: ZoneInfo
    seguridad: Seguridad
    taller: Taller
    fotos: Fotos
    notificador: Notificador
    reloj: Callable[[], datetime] = ahora_utc


def armar(config: Config | None = None, reloj: Callable[[], datetime] = ahora_utc, n_scrypt: int = 2**17,
          notificador: Notificador | None = None) -> Servicios:
    config = config or config_mod.cargar()
    negocio = negocio_mod.cargar(config.negocio_archivo)
    try:
        zona = ZoneInfo(config.zona_horaria)
    except Exception:  # noqa: BLE001 - ZoneInfoNotFoundError o nombre inválido
        raise ValueError(f"ZONA_HORARIA desconocida: {config.zona_horaria!r}") from None
    base = Base(config.base_datos)
    seguridad = Seguridad(base, config.sesion_horas, n_scrypt)
    if config.dueno_usuario and config.dueno_clave and not seguridad.hay_usuarios():
        seguridad.crear_usuario(config.dueno_usuario, "Dueño", "dueno", config.dueno_clave, reloj())
        log.warning("Se creó el usuario dueño '%s' desde el .env: cambiá la clave al entrar", config.dueno_usuario)
    return Servicios(
        config=config, negocio=negocio, base=base, zona=zona, seguridad=seguridad,
        taller=Taller(base, negocio, zona, config.link_dias),
        fotos=Fotos(base, config.carpeta_fotos, config.foto_max_mb * 1024 * 1024, config.fotos_por_orden),
        notificador=notificador or armar_notificador(base, negocio, config), reloj=reloj)
