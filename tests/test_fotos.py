"""Fotos de recepción: tipo real, tamaño, cantidad, EXIF borrado, acceso con sesión."""

import io

from fastapi.testclient import TestClient
from PIL import Image

from conftest import csrf_de, jpg, nueva_orden


def _subir(cliente, oid, archivos):
    csrf = csrf_de(cliente, f"/ordenes/{oid}")
    return cliente.post(f"/ordenes/{oid}/fotos", data={"csrf": csrf},
                        files=[("fotos", (nombre, datos, tipo)) for nombre, datos, tipo in archivos])


def test_subir_foto_borra_ubicacion_y_achica(dueno, servicios):
    oid = nueva_orden(dueno)
    r = _subir(dueno, oid, [("frente.jpg", jpg(3000, 2000, exif_gps=True), "image/jpeg")])
    assert "tipo=ok" in r.headers["location"], r.headers["location"]
    foto = servicios.taller.orden(oid)["fotos"][0]
    assert max(foto["ancho"], foto["alto"]) == 1600
    r = dueno.get(f"/fotos/{foto['id']}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    img = Image.open(io.BytesIO(r.content))
    assert not img.getexif() and "exif" not in img.info
    assert "frente.jpg" not in foto["archivo"]  # el nombre en disco es aleatorio


def test_png_y_varias_fotos(dueno, servicios):
    oid = nueva_orden(dueno)
    png = io.BytesIO()
    Image.new("RGBA", (300, 200), (0, 0, 255, 128)).save(png, "PNG")
    r = _subir(dueno, oid, [("a.png", png.getvalue(), "image/png"), ("b.jpg", jpg(), "image/jpeg")])
    assert "2+foto" in r.headers["location"]
    assert len(servicios.taller.orden(oid)["fotos"]) == 2


def test_archivo_disfrazado_de_foto(dueno, servicios):
    oid = nueva_orden(dueno)
    r = _subir(dueno, oid, [("virus.jpg", b"MZ\x90\x00" + b"\x00" * 500, "image/jpeg")])
    assert "tipo=error" in r.headers["location"]
    r = _subir(dueno, oid, [("pagina.jpg", b"<html><script>alert(1)</script>", "image/jpeg")])
    assert "tipo=error" in r.headers["location"]
    # Cabecera de JPG válida pero el resto basura: Pillow no la puede abrir
    r = _subir(dueno, oid, [("rota.jpg", b"\xff\xd8\xff\xe0" + b"basura" * 100, "image/jpeg")])
    assert "tipo=error" in r.headers["location"]
    assert servicios.taller.orden(oid)["fotos"] == []
    assert not list(servicios.config.carpeta_fotos.glob("*")) if servicios.config.carpeta_fotos.exists() else True


def test_foto_demasiado_pesada(dueno, servicios):
    oid = nueva_orden(dueno)
    pesada = jpg() + b"\x00" * (1024 * 1024 + 10)  # FOTO_MAX_MB=1 en las pruebas
    r = _subir(dueno, oid, [("pesada.jpg", pesada, "image/jpeg")])
    assert "tipo=error" in r.headers["location"] and "MB" in r.headers["location"] or "1+MB" in r.headers["location"]
    assert servicios.taller.orden(oid)["fotos"] == []


def test_maximo_de_fotos_por_orden(dueno, servicios):
    oid = nueva_orden(dueno)
    assert "tipo=ok" in _subir(dueno, oid, [(f"{i}.jpg", jpg(), "image/jpeg") for i in range(4)]).headers["location"]
    r = _subir(dueno, oid, [(f"{i}.jpg", jpg(), "image/jpeg") for i in range(2)])  # máximo 5 en las pruebas
    assert "tipo=error" in r.headers["location"]
    assert len(servicios.taller.orden(oid)["fotos"]) == 4
    assert len(list(servicios.config.carpeta_fotos.glob("*.jpg"))) == 4  # no quedaron archivos huérfanos


def test_demasiadas_fotos_en_un_envio(dueno):
    oid = nueva_orden(dueno)
    r = _subir(dueno, oid, [(f"{i}.jpg", jpg(50, 50), "image/jpeg") for i in range(7)])
    assert "tipo=error" in r.headers["location"]


def test_subir_sin_csrf(dueno, servicios):
    oid = nueva_orden(dueno)
    r = dueno.post(f"/ordenes/{oid}/fotos", files=[("fotos", ("a.jpg", jpg(), "image/jpeg"))])
    assert "tipo=error" in r.headers["location"]
    assert servicios.taller.orden(oid)["fotos"] == []


def test_empleado_no_borra_fotos_de_recepcion(empleado, servicios):
    oid = nueva_orden(empleado)
    _subir(empleado, oid, [("a.jpg", jpg(), "image/jpeg")])
    foto = servicios.taller.orden(oid)["fotos"][0]
    assert f"/fotos/{foto['id']}/borrar" not in empleado.get(f"/ordenes/{oid}").text
    csrf = csrf_de(empleado, f"/ordenes/{oid}")
    assert empleado.post(f"/ordenes/{oid}/fotos/{foto['id']}/borrar", data={"csrf": csrf}).status_code == 403
    assert len(servicios.taller.orden(oid)["fotos"]) == 1


def test_foto_requiere_sesion_y_se_borra(dueno, app, servicios):
    oid = nueva_orden(dueno)
    _subir(dueno, oid, [("a.jpg", jpg(), "image/jpeg")])
    foto = servicios.taller.orden(oid)["fotos"][0]
    assert TestClient(app, follow_redirects=False).get(f"/fotos/{foto['id']}").status_code == 303
    otra = nueva_orden(dueno, patente="ZZ999ZZ")
    csrf = csrf_de(dueno, f"/ordenes/{oid}")
    r = dueno.post(f"/ordenes/{otra}/fotos/{foto['id']}/borrar", data={"csrf": csrf})
    assert r.status_code == 404  # una foto de otra orden no se borra cambiando el número
    r = dueno.post(f"/ordenes/{oid}/fotos/{foto['id']}/borrar", data={"csrf": csrf})
    assert "tipo=ok" in r.headers["location"]
    assert not (servicios.config.carpeta_fotos / foto["archivo"]).exists()
    assert dueno.get(f"/fotos/{foto['id']}").status_code == 404
