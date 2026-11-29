"""Usuarios, contraseñas (scrypt), sesiones del lado del servidor, CSRF y límite de intentos de login."""

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from .base import Base
from .formato import a_texto, de_texto

ROLES = {"dueno": "Dueño", "empleado": "Empleado"}
MAX_INTENTOS, VENTANA_MIN = 5, 15


# ------------------------------------------------------------------ contraseñas
def hash_clave(clave: str, n: int = 2**17) -> str:
    """scrypt (N=2^17, r=8, p=1, recomendado por OWASP). Los parámetros quedan en el hash."""
    sal = secrets.token_bytes(16)
    h = hashlib.scrypt(clave.encode(), salt=sal, n=n, r=8, p=1, maxmem=256 * 1024 * 1024, dklen=32)
    return f"scrypt${n}$8$1${sal.hex()}${h.hex()}"


def verificar_clave(clave: str, guardado: str) -> bool:
    try:
        algoritmo, n, r, p, sal, esperado = guardado.split("$")
        if algoritmo != "scrypt":
            return False
        h = hashlib.scrypt(clave.encode(), salt=bytes.fromhex(sal), n=int(n), r=int(r), p=int(p),
                           maxmem=256 * 1024 * 1024, dklen=32)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(h, bytes.fromhex(esperado))


def validar_clave_nueva(clave: str) -> None:
    if len(clave) < 8:
        raise ValueError("La contraseña tiene que tener al menos 8 caracteres")
    if len(clave) > 128:
        raise ValueError("La contraseña es demasiado larga")


def _sha(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()


def iguales(a: str, b: str) -> bool:
    """compare_digest sobre bytes: con texto no ASCII, compare_digest(str, str) lanza TypeError (guía, tema 04)."""
    return hmac.compare_digest(a.encode("utf-8", "replace"), b.encode("utf-8", "replace"))


@dataclass(frozen=True)
class Usuario:
    id: int
    usuario: str
    nombre: str
    rol: str

    @property
    def es_dueno(self) -> bool:
        return self.rol == "dueno"


@dataclass(frozen=True)
class Sesion:
    usuario: Usuario
    csrf: str


class DemasiadosIntentos(Exception):
    def __init__(self, segundos: int):
        super().__init__("Demasiados intentos")
        self.segundos = segundos


class Seguridad:
    def __init__(self, base: Base, horas_sesion: int = 12, n_scrypt: int = 2**17):
        self.base, self.horas_sesion, self.n = base, horas_sesion, n_scrypt
        # Hash de mentira para gastar el mismo tiempo cuando el usuario no existe (no revela si existe).
        self._hash_falso = hash_clave(secrets.token_hex(8), n_scrypt)

    # -------------------------------------------------------------- usuarios
    def crear_usuario(self, usuario: str, nombre: str, rol: str, clave: str, ahora: datetime) -> int:
        usuario = usuario.strip().lower()
        if not re.fullmatch(r"[a-z0-9._-]{3,30}", usuario):
            raise ValueError("Usuario: de 3 a 30 letras sin acentos, números, punto o guion")
        if rol not in ROLES:
            raise ValueError("Rol inválido")
        nombre = " ".join(nombre.split())[:80]
        if not nombre:
            raise ValueError("Falta el nombre")
        validar_clave_nueva(clave)
        with self.base.transaccion() as c:
            if c.execute("SELECT 1 FROM usuarios WHERE usuario = ?", (usuario,)).fetchone():
                raise ValueError("Ese usuario ya existe")
            cur = c.execute("INSERT INTO usuarios (usuario, nombre, rol, clave_hash, creado) VALUES (?, ?, ?, ?, ?)",
                            (usuario, nombre, rol, hash_clave(clave, self.n), a_texto(ahora)))
            return cur.lastrowid

    def hay_usuarios(self) -> bool:
        return self.base.uno("SELECT 1 FROM usuarios LIMIT 1") is not None

    def usuarios(self) -> list[dict]:
        return [dict(f) for f in self.base.todos(
            "SELECT id, usuario, nombre, rol, activo, creado FROM usuarios ORDER BY activo DESC, nombre, id")]

    def cambiar_clave(self, usuario_id: int, clave: str) -> None:
        validar_clave_nueva(clave)
        with self.base.transaccion() as c:
            c.execute("UPDATE usuarios SET clave_hash = ? WHERE id = ?", (hash_clave(clave, self.n), usuario_id))
            c.execute("DELETE FROM sesiones WHERE usuario_id = ?", (usuario_id,))  # cierra sus otras sesiones

    def activar(self, usuario_id: int, activo: bool) -> None:
        with self.base.transaccion() as c:
            fila = c.execute("SELECT rol, activo FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
            if not fila:
                raise LookupError("No existe ese usuario")
            if not activo and fila["rol"] == "dueno":
                otros = c.execute("SELECT COUNT(*) FROM usuarios WHERE rol = 'dueno' AND activo = 1 AND id <> ?",
                                  (usuario_id,)).fetchone()[0]
                if not otros:
                    raise ValueError("No se puede desactivar al único dueño")
            c.execute("UPDATE usuarios SET activo = ? WHERE id = ?", (int(activo), usuario_id))
            if not activo:
                c.execute("DELETE FROM sesiones WHERE usuario_id = ?", (usuario_id,))

    # -------------------------------------------------------------- login
    def _controlar_intentos(self, clave: str, ahora: datetime) -> None:
        desde = a_texto(ahora - timedelta(minutes=VENTANA_MIN))
        filas = self.base.todos("SELECT fecha FROM intentos_login WHERE clave = ? AND fecha > ? ORDER BY fecha",
                                (clave, desde))
        if len(filas) >= MAX_INTENTOS:
            libre = de_texto(filas[0]["fecha"]) + timedelta(minutes=VENTANA_MIN)
            raise DemasiadosIntentos(max(1, int((libre - ahora).total_seconds())))

    def verificar(self, usuario: str, clave: str, ip: str, ahora: datetime):
        """Controla usuario y clave con límite de intentos. Devuelve la fila del usuario o None."""
        usuario = usuario.strip().lower()[:30]
        claves_limite = (f"ip:{ip}", f"usuario:{usuario}")
        for clave_limite in claves_limite:
            self._controlar_intentos(clave_limite, ahora)
        fila = self.base.uno("SELECT * FROM usuarios WHERE usuario = ? AND activo = 1", (usuario,))
        ok = verificar_clave(clave[:128], fila["clave_hash"] if fila else self._hash_falso) and fila is not None
        if not ok:
            with self.base.transaccion() as c:
                c.executemany("INSERT INTO intentos_login (clave, fecha) VALUES (?, ?)",
                              [(k, a_texto(ahora)) for k in claves_limite])
                c.execute("DELETE FROM intentos_login WHERE fecha < ?", (a_texto(ahora - timedelta(days=1)),))
            return None
        with self.base.conexion() as c:
            c.execute("DELETE FROM intentos_login WHERE clave = ?", (f"usuario:{usuario}",))
        return fila

    def entrar(self, usuario: str, clave: str, ip: str, ahora: datetime) -> tuple[str, Sesion] | None:
        """Devuelve (id de sesión para la cookie, sesión) o None. Lanza DemasiadosIntentos."""
        fila = self.verificar(usuario, clave, ip, ahora)
        if not fila:
            return None
        id_sesion, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        with self.base.transaccion() as c:
            c.execute("DELETE FROM sesiones WHERE ultima < ?", (a_texto(ahora - timedelta(hours=self.horas_sesion)),))
            c.execute("INSERT INTO sesiones (id_hash, usuario_id, csrf, creada, ultima) VALUES (?, ?, ?, ?, ?)",
                      (_sha(id_sesion), fila["id"], csrf, a_texto(ahora), a_texto(ahora)))
        return id_sesion, Sesion(Usuario(fila["id"], fila["usuario"], fila["nombre"], fila["rol"]), csrf)

    def sesion(self, id_sesion: str | None, ahora: datetime) -> Sesion | None:
        if not id_sesion or len(id_sesion) > 100:
            return None
        fila = self.base.uno(
            "SELECT s.csrf, s.ultima, u.id, u.usuario, u.nombre, u.rol FROM sesiones s "
            "JOIN usuarios u ON u.id = s.usuario_id WHERE s.id_hash = ? AND u.activo = 1", (_sha(id_sesion),))
        if not fila:
            return None
        if de_texto(fila["ultima"]) < ahora - timedelta(hours=self.horas_sesion):
            self.salir(id_sesion)
            return None
        if de_texto(fila["ultima"]) < ahora - timedelta(minutes=5):  # no escribir en cada pedido
            with self.base.conexion() as c:
                c.execute("UPDATE sesiones SET ultima = ? WHERE id_hash = ?", (a_texto(ahora), _sha(id_sesion)))
        return Sesion(Usuario(fila["id"], fila["usuario"], fila["nombre"], fila["rol"]), fila["csrf"])

    def salir(self, id_sesion: str | None) -> None:
        if id_sesion:
            with self.base.conexion() as c:
                c.execute("DELETE FROM sesiones WHERE id_hash = ?", (_sha(id_sesion),))
