"""Fotos de recepción: subida segura.

- Tipo real por los primeros bytes (JPG, PNG, WEBP), no por la extensión ni el Content-Type del navegador.
- Tamaño contado mientras se lee (no se carga un archivo gigante en memoria).
- Pillow abre y vuelve a guardar la imagen: se borra el EXIF (ubicación GPS del celular), se achica a 1600 px y
  un archivo "disfrazado" de imagen no llega al disco. Nombre en disco aleatorio: no se usa el nombre que mandan.
"""

import io
import secrets
import warnings
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from .base import Base
from .formato import a_texto
from .ordenes import Actor, ErrorOrden, NoEncontrado

FIRMAS = {b"\xff\xd8\xff": "jpg", b"\x89PNG\r\n\x1a\n": "png"}
LADO_MAXIMO = 1600
MAX_PIXELES = 40_000_000  # 40 MP: más que eso es una foto rarísima o una "bomba de descompresión"


class ErrorFoto(ErrorOrden):
    pass


def tipo_por_firma(cabeza: bytes) -> str | None:
    for firma, tipo in FIRMAS.items():
        if cabeza.startswith(firma):
            return tipo
    if cabeza[:4] == b"RIFF" and cabeza[8:12] == b"WEBP":
        return "webp"
    return None


async def leer_limitado(archivo, maximo: int) -> bytes:
    """Lee un UploadFile por trozos de 64 KB y corta apenas pasa el máximo."""
    partes, total = [], 0
    while True:
        trozo = await archivo.read(64 * 1024)
        if not trozo:
            break
        total += len(trozo)
        if total > maximo:
            raise ErrorFoto(f"La foto '{_nombre(archivo)}' pesa más de {maximo // (1024 * 1024)} MB")
        partes.append(trozo)
    return b"".join(partes)


def _nombre(archivo) -> str:
    return (getattr(archivo, "filename", "") or "sin nombre")[:60]


def procesar_imagen(datos: bytes, nombre: str = "") -> tuple[bytes, int, int]:
    """Valida y re-codifica como JPG sin metadatos. Devuelve (bytes, ancho, alto)."""
    if not datos:
        raise ErrorFoto(f"La foto '{nombre}' está vacía")
    if not tipo_por_firma(datos[:16]):
        raise ErrorFoto(f"'{nombre}' no es una foto JPG, PNG o WEBP")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(datos)) as img:
                if img.width * img.height > MAX_PIXELES:
                    raise ErrorFoto(f"La foto '{nombre}' tiene demasiados píxeles")
                img.load()
                img = ImageOps.exif_transpose(img)  # respeta la orientación del celular antes de borrar el EXIF
                img = img.convert("RGB")
                img.thumbnail((LADO_MAXIMO, LADO_MAXIMO))
                salida = io.BytesIO()
                img.save(salida, "JPEG", quality=82, optimize=True)  # sin exif=: no se copian metadatos
                return salida.getvalue(), img.width, img.height
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError,
            Image.DecompressionBombWarning):
        raise ErrorFoto(f"No se pudo leer la foto '{nombre}' (¿archivo dañado?)") from None


@dataclass
class Fotos:
    base: Base
    carpeta: Path
    max_bytes: int
    max_por_orden: int

    def ruta(self, archivo: str) -> Path:
        return self.carpeta / archivo

    def guardar(self, orden_id: int, imagenes: list[tuple[bytes, int, int]], actor: Actor, ahora: datetime,
                anotar) -> int:
        """imagenes: salidas de procesar_imagen. anotar: Taller._anotar (registro en la misma transacción)."""
        self.carpeta.mkdir(parents=True, exist_ok=True)
        escritos: list[Path] = []
        try:
            with self.base.transaccion() as c:
                if not c.execute("SELECT 1 FROM ordenes WHERE id = ?", (orden_id,)).fetchone():
                    raise NoEncontrado("No existe esa orden")
                ya = c.execute("SELECT COUNT(*) FROM fotos WHERE orden_id = ?", (orden_id,)).fetchone()[0]
                if ya + len(imagenes) > self.max_por_orden:
                    raise ErrorFoto(f"Máximo {self.max_por_orden} fotos por orden (ya tiene {ya})")
                for datos, ancho, alto in imagenes:
                    archivo = f"{orden_id}-{secrets.token_hex(12)}.jpg"
                    destino = self.ruta(archivo)
                    destino.write_bytes(datos)
                    escritos.append(destino)
                    c.execute("INSERT INTO fotos (orden_id, archivo, ancho, alto, bytes, subida, usuario_id) "
                              "VALUES (?, ?, ?, ?, ?, ?, ?)",
                              (orden_id, archivo, ancho, alto, len(datos), a_texto(ahora), actor.usuario_id))
                anotar(c, ahora, actor, "orden", orden_id, "subió fotos", f"{len(imagenes)} foto(s)", orden_id)
        except BaseException:
            for ruta in escritos:  # si la base no guardó, no dejar archivos huérfanos
                ruta.unlink(missing_ok=True)
            raise
        return len(imagenes)

    def foto(self, foto_id: int) -> dict:
        fila = self.base.uno("SELECT * FROM fotos WHERE id = ?", (foto_id,))
        if not fila:
            raise NoEncontrado("No existe esa foto")
        return dict(fila)

    def borrar(self, orden_id: int, foto_id: int, actor: Actor, ahora: datetime, anotar) -> None:
        with self.base.transaccion() as c:
            fila = c.execute("SELECT * FROM fotos WHERE id = ? AND orden_id = ?", (foto_id, orden_id)).fetchone()
            if not fila:
                raise NoEncontrado("Esa foto no es de esta orden")
            c.execute("DELETE FROM fotos WHERE id = ?", (foto_id,))
            anotar(c, ahora, actor, "orden", orden_id, "borró una foto", "", orden_id)
        self.ruta(fila["archivo"]).unlink(missing_ok=True)
