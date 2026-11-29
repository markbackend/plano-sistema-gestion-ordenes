import io
import re
import shutil
import sys
import zlib
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from taller.app import crear_app  # noqa: E402
from taller.avisos import EmailFalso, Notificador, WhatsAppFalso  # noqa: E402
from taller.config import Config  # noqa: E402
from taller.servicios import armar  # noqa: E402

AHORA = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)  # 12:00 en Buenos Aires


class Reloj:
    def __init__(self, momento=AHORA):
        self.momento = momento

    def __call__(self):
        return self.momento


@pytest.fixture
def reloj():
    return Reloj()


@pytest.fixture
def config(tmp_path):
    negocio = tmp_path / "negocio.json"
    shutil.copy(RAIZ / "negocio.json", negocio)
    return Config(base_datos=tmp_path / "taller.db", carpeta_fotos=tmp_path / "fotos", negocio_archivo=negocio,
                  url_publica="https://taller.ejemplo.com", foto_max_mb=1, fotos_por_orden=5)


@pytest.fixture
def servicios(config, reloj):
    s = armar(config, reloj=reloj, n_scrypt=2**10)
    s.notificador = Notificador(s.base, s.negocio, config, WhatsAppFalso(), EmailFalso(), simulado=True)
    s.seguridad.crear_usuario("dueno", "Carlos", "dueno", "clave-dueno-1", reloj())
    s.seguridad.crear_usuario("empleado", "Lucas", "empleado", "clave-empleado-1", reloj())
    return s


@pytest.fixture
def app(servicios):
    return crear_app(servicios)


def _entrar(app, usuario, clave):
    c = TestClient(app, base_url="http://testserver", follow_redirects=False)
    r = c.post("/entrar", data={"usuario": usuario, "clave": clave, "ir": "/"})
    assert r.status_code == 303 and r.headers["location"] == "/", r.text
    return c


@pytest.fixture
def dueno(app):
    return _entrar(app, "dueno", "clave-dueno-1")


@pytest.fixture
def empleado(app):
    return _entrar(app, "empleado", "clave-empleado-1")


@pytest.fixture
def anonimo(app):
    return TestClient(app, follow_redirects=False)


def csrf_de(cliente, ruta="/"):
    r = cliente.get(ruta)
    m = re.search(r"name='csrf' value='([^']+)'", r.text)
    assert m, r.text[:500]
    return m.group(1)


def nueva_orden(cliente, patente="AB 123 CD", nombre="María González", telefono=None, email=""):
    if telefono is None:  # cada patente nueva es otro cliente (no se permiten teléfonos repetidos)
        telefono = "351 15 512-3456" if patente == "AB 123 CD" else tel_de(patente)
    csrf = csrf_de(cliente, "/ordenes/nueva")
    r = cliente.post("/ordenes/nueva", data={
        "csrf": csrf, "cl_nombre": nombre, "cl_telefono": telefono, "cl_email": email,
        "eq_patente": patente, "eq_marca": "Volkswagen", "eq_modelo": "Gol", "eq_anio": "2017",
        "or_km": "84.300", "or_combustible": "1/2", "falla": "Ruido en el tren delantero", "observaciones": "Rayón"})
    assert r.status_code == 303, r.text
    return int(r.headers["location"].split("/ordenes/")[1].split("?")[0])


def tel_de(patente: str) -> str:
    return f"35150{zlib.crc32(patente.encode()) % 100000:05d}"


def post(cliente, ruta, datos=None, desde=None):
    csrf = csrf_de(cliente, desde or "/")
    return cliente.post(ruta, data={"csrf": csrf, **(datos or {})})


def jpg(ancho=640, alto=480, exif_gps=False) -> bytes:
    img = Image.new("RGB", (ancho, alto), (200, 30, 30))
    salida = io.BytesIO()
    if exif_gps:
        exif = Image.Exif()
        exif[0x010F] = "MarcaCelular"       # Make
        exif[0x8825] = {2: (34.0, 36.0, 0.0)}  # GPSInfo
        img.save(salida, "JPEG", exif=exif)
    else:
        img.save(salida, "JPEG")
    return salida.getvalue()
