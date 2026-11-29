"""Páginas y seguridad: login, sesiones, CSRF, roles, flujo completo por la web, link público, PDF y Excel."""

import io
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from conftest import csrf_de, nueva_orden, post


def _token_del_aviso(servicios):
    plantilla = servicios.notificador.whatsapp.enviados[-1]
    assert plantilla.nombre == "presupuesto_orden"
    return plantilla.parametro_boton


# ------------------------------------------------------------------ login y sesión
def test_sin_sesion_redirige_al_login(anonimo):
    for ruta in ("/", "/ordenes", "/ordenes/1", "/clientes", "/usuarios", "/exportar.xlsx", "/fotos/1",
                 "/ordenes/1/presupuesto.pdf"):
        r = anonimo.get(ruta)
        assert r.status_code == 303 and r.headers["location"].startswith("/entrar"), ruta
    r = anonimo.post("/ordenes/1/estado", data={"nuevo": "listo"})
    assert r.status_code == 303 and r.headers["location"].startswith("/entrar")


def test_login_incorrecto_mensaje_generico(anonimo):
    r1 = anonimo.post("/entrar", data={"usuario": "dueno", "clave": "mala-clave"})
    r2 = anonimo.post("/entrar", data={"usuario": "no-existe", "clave": "mala-clave"})
    assert r1.headers["location"] == r2.headers["location"]
    assert "incorrectos" in anonimo.get(r1.headers["location"]).text


def test_mensaje_inventado_en_la_url_no_se_muestra(anonimo):
    falso = "Pagá por transferencia al alias estafa.mp"
    for ruta in (f"/entrar?aviso={falso}&tipo=ok", f"/entrar?aviso={falso}&tipo=ok&f=abc123"):
        assert "estafa" not in anonimo.get(ruta).text
    r = anonimo.post("/entrar", data={"usuario": "dueno", "clave": "mala-clave"})
    assert "f=" in r.headers["location"] and "incorrectos" in anonimo.get(r.headers["location"]).text
    cambiado = r.headers["location"].replace("incorrectos", "estafa")
    assert "estafa" not in anonimo.get(cambiado).text  # cambiar el texto rompe la firma


def test_login_cookie_segura(app):
    c = TestClient(app, follow_redirects=False)
    r = c.post("/entrar", data={"usuario": "dueno", "clave": "clave-dueno-1"})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/" in cookie


def test_limite_de_intentos(anonimo, app):
    for _ in range(5):
        anonimo.post("/entrar", data={"usuario": "dueno", "clave": "mala"})
    r = anonimo.post("/entrar", data={"usuario": "dueno", "clave": "clave-dueno-1"})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    assert "Demasiados intentos" in r.text


def test_redireccion_abierta_bloqueada(app):
    c = TestClient(app, follow_redirects=False)
    for ir in ("//malo.com", "https://malo.com", "/\\malo.com"):
        r = c.post("/entrar", data={"usuario": "dueno", "clave": "clave-dueno-1", "ir": ir})
        assert r.headers["location"] == "/", ir
    r = c.post("/entrar", data={"usuario": "dueno", "clave": "clave-dueno-1", "ir": "/clientes"})
    assert r.headers["location"] == "/clientes"


def test_salir_cierra_la_sesion_en_el_servidor(dueno):
    cookie = dueno.cookies.get("sesion")
    r = post(dueno, "/salir")
    assert r.status_code == 303
    otro = TestClient(dueno.app, follow_redirects=False, cookies={"sesion": cookie})
    assert otro.get("/").status_code == 303  # la cookie robada ya no sirve


def test_sesion_vence_por_inactividad(dueno, reloj):
    reloj.momento += timedelta(hours=13)
    assert dueno.get("/").status_code == 303


def test_usuario_desactivado_pierde_la_sesion(dueno, empleado, servicios):
    empleado_id = next(u["id"] for u in servicios.seguridad.usuarios() if u["usuario"] == "empleado")
    r = post(dueno, f"/usuarios/{empleado_id}/activo", {"activo": "0"}, "/usuarios")
    assert r.status_code == 303
    assert empleado.get("/").status_code == 303


def test_cambiar_mi_clave(empleado, app):
    r = post(empleado, "/cuenta/clave", {"actual": "mala", "nueva": "otra-clave-9"}, "/cuenta")
    assert "aviso=" in r.headers["location"] and "tipo=error" in r.headers["location"]
    r = post(empleado, "/cuenta/clave", {"actual": "clave-empleado-1", "nueva": "otra-clave-9"}, "/cuenta")
    assert r.headers["location"].startswith("/entrar")
    c = TestClient(app, follow_redirects=False)
    assert c.post("/entrar", data={"usuario": "empleado", "clave": "otra-clave-9"}).headers["location"] == "/"


# ------------------------------------------------------------------ CSRF y roles
def test_post_sin_csrf_no_hace_nada(dueno, servicios):
    oid = nueva_orden(dueno)
    r = dueno.post(f"/ordenes/{oid}/estado", data={"nuevo": "en_diagnostico"})
    assert "tipo=error" in r.headers["location"]
    r = dueno.post(f"/ordenes/{oid}/estado", data={"nuevo": "en_diagnostico", "csrf": "inventado-ñ"})
    assert "tipo=error" in r.headers["location"]
    assert servicios.taller.orden(oid)["estado"] == "recibido"


def test_csrf_de_otra_sesion_no_sirve(dueno, empleado, servicios):
    oid = nueva_orden(dueno)
    csrf_empleado = csrf_de(empleado)
    r = dueno.post(f"/ordenes/{oid}/estado", data={"nuevo": "en_diagnostico", "csrf": csrf_empleado})
    assert "tipo=error" in r.headers["location"]


def test_empleado_no_entra_a_lo_del_dueno(empleado):
    for ruta in ("/usuarios", "/registro", "/exportar.xlsx"):
        assert empleado.get(ruta).status_code == 403, ruta
    r = post(empleado, "/usuarios", {"usuario": "colado", "nombre": "X", "rol": "dueno", "clave": "12345678"})
    assert r.status_code == 403
    assert "Usuarios" not in empleado.get("/").text.split("<h1>")[0]  # el menú no lo muestra


def test_dueno_crea_empleado_y_no_se_puede_desactivar_a_si_mismo(dueno, servicios):
    r = post(dueno, "/usuarios", {"usuario": "nuevo.mecanico", "nombre": "Juan", "rol": "empleado", "clave": "12345678"},
             "/usuarios")
    assert "tipo=ok" in r.headers["location"]
    yo = next(u["id"] for u in servicios.seguridad.usuarios() if u["usuario"] == "dueno")
    r = post(dueno, f"/usuarios/{yo}/activo", {"activo": "0"}, "/usuarios")
    assert "tipo=error" in r.headers["location"]
    r = post(dueno, "/usuarios", {"usuario": "x", "nombre": "Corto", "rol": "empleado", "clave": "123"}, "/usuarios")
    assert "tipo=error" in r.headers["location"]


# ------------------------------------------------------------------ flujo completo por la web
def test_flujo_completo_por_la_web(dueno, empleado, anonimo, servicios):
    oid = nueva_orden(empleado)
    pagina = empleado.get(f"/ordenes/{oid}").text
    assert "Empezar diagnóstico" in pagina and "OT-" in pagina
    post(empleado, f"/ordenes/{oid}/estado", {"nuevo": "en_diagnostico"}, f"/ordenes/{oid}")
    r = post(empleado, f"/ordenes/{oid}/items", {"tipo": "mano_obra", "descripcion": "Cambio de bujes",
                                                 "cantidad": "1", "precio": "45.000"}, f"/ordenes/{oid}")
    assert "tipo=ok" in r.headers["location"]
    post(empleado, f"/ordenes/{oid}/items", {"tipo": "repuesto", "descripcion": "Buje", "cantidad": "2",
                                             "precio": "$ 18.500,50"}, f"/ordenes/{oid}")
    r = post(empleado, f"/ordenes/{oid}/items", {"tipo": "repuesto", "descripcion": "X", "cantidad": "1",
                                                 "precio": "1,234.50"}, f"/ordenes/{oid}")
    assert "tipo=error" in r.headers["location"]  # monto ambiguo
    pagina = empleado.get(f"/ordenes/{oid}").text
    assert "$ 82.001,00" in pagina and "$ 99.221,21" in pagina  # 45.000 + 37.001 + 21 % IVA
    post(empleado, f"/ordenes/{oid}/enviar-presupuesto", {}, f"/ordenes/{oid}")
    token = _token_del_aviso(servicios)
    enviado = servicios.notificador.whatsapp.enviados[-1]
    assert enviado.para == "5493515123456" and enviado.parametros == ("María", f"OT-{oid:05d}", "99.221,21")

    publica = anonimo.get(f"/p/{token}")
    assert publica.status_code == 200 and "Aprobar presupuesto" in publica.text and "$ 99.221,21" in publica.text
    assert publica.headers["referrer-policy"] == "no-referrer"
    assert "Rayón" not in publica.text  # datos internos de la recepción no van al cliente
    r = anonimo.post(f"/p/{token}", data={"decision": "aprobar", "comentario": "Dale <b>gracias</b>"})
    assert r.status_code == 303
    publica = anonimo.get(r.headers["location"]).text
    assert "Aprobaste este presupuesto" in publica and "Aprobar presupuesto" not in publica
    assert anonimo.post(f"/p/{token}", data={"decision": "rechazar"}).status_code == 303
    assert servicios.taller.orden(oid)["decision"] == "aprobado"

    for nuevo in ("en_reparacion", "listo", "entregado"):
        r = post(dueno, f"/ordenes/{oid}/estado", {"nuevo": nuevo}, f"/ordenes/{oid}")
        assert "tipo=ok" in r.headers["location"], nuevo
    pagina = dueno.get(f"/ordenes/{oid}").text
    assert "Cliente (link)" in pagina and "&lt;b&gt;gracias&lt;/b&gt;" in pagina
    eventos = [a["evento"] for a in reversed(servicios.taller.orden(oid)["avisos"])]
    assert eventos == ["en_diagnostico", "presupuestado", "aprobado", "listo", "entregado"]
    assert all(a["estado"] == "simulado" for a in servicios.taller.orden(oid)["avisos"])


def test_doble_clic_en_cambiar_estado(dueno, servicios):
    oid = nueva_orden(dueno)
    csrf = csrf_de(dueno, f"/ordenes/{oid}")
    r1 = dueno.post(f"/ordenes/{oid}/estado", data={"csrf": csrf, "nuevo": "en_diagnostico"})
    r2 = dueno.post(f"/ordenes/{oid}/estado", data={"csrf": csrf, "nuevo": "en_diagnostico"})
    assert "tipo=ok" in r1.headers["location"] and "tipo=error" in r2.headers["location"]
    assert len([a for a in servicios.taller.orden(oid)["avisos"] if a["evento"] == "en_diagnostico"]) == 1


def test_link_publico_invalido_o_vencido(anonimo, dueno, servicios, reloj):
    assert anonimo.get("/p/no-existe").status_code == 404
    assert anonimo.get("/p/" + "a" * 500).status_code == 404
    assert anonimo.post("/p/no-existe", data={"decision": "aprobar"}).status_code == 404
    oid = nueva_orden(dueno)
    post(dueno, f"/ordenes/{oid}/estado", {"nuevo": "en_diagnostico"})
    post(dueno, f"/ordenes/{oid}/items", {"tipo": "repuesto", "descripcion": "Filtro", "cantidad": "1", "precio": "100"})
    post(dueno, f"/ordenes/{oid}/enviar-presupuesto")
    token = _token_del_aviso(servicios)
    reloj.momento += timedelta(days=30)
    assert "ya no está activo" in anonimo.get(f"/p/{token}").text
    r = anonimo.post(f"/p/{token}", data={"decision": "aprobar"})
    assert "tipo=error" in r.headers["location"]
    assert servicios.taller.orden(oid)["estado"] == "presupuestado"


def test_aprobado_por_telefono(dueno, servicios):
    oid = nueva_orden(dueno)
    post(dueno, f"/ordenes/{oid}/estado", {"nuevo": "en_diagnostico"})
    post(dueno, f"/ordenes/{oid}/items", {"tipo": "repuesto", "descripcion": "Filtro", "cantidad": "1", "precio": "100"})
    post(dueno, f"/ordenes/{oid}/enviar-presupuesto")
    r = post(dueno, f"/ordenes/{oid}/aprobar")
    assert "tipo=ok" in r.headers["location"]
    o = servicios.taller.orden(oid)
    assert o["estado"] == "aprobado" and o["historial"][0]["actor"] == "Carlos"


def test_nueva_orden_con_error_conserva_lo_escrito(dueno):
    csrf = csrf_de(dueno, "/ordenes/nueva")
    r = dueno.post("/ordenes/nueva", data={"csrf": csrf, "cl_nombre": "Ana Ruiz", "cl_telefono": "123",
                                           "eq_patente": "AD321KL", "eq_marca": "Chevrolet", "eq_modelo": "Onix",
                                           "falla": "Frena mal"})
    assert r.status_code == 422 and "No entendí el teléfono" in r.text
    assert "value='Ana Ruiz'" in r.text and "Frena mal" in r.text


def test_orden_desde_ficha_del_cliente(dueno, servicios):
    oid = nueva_orden(dueno)
    servicios.taller.cambiar_estado(oid, "en_diagnostico", __import__("taller.ordenes").ordenes.Actor(1, "x"),
                                    servicios.reloj())
    cliente_id = servicios.taller.orden(oid)["cliente_id"]
    ficha = dueno.get(f"/clientes/{cliente_id}").text
    assert "con orden abierta" in ficha
    r = post(dueno, f"/clientes/{cliente_id}/equipos", {"eq_patente": "ZZ999ZZ", "eq_marca": "Ford", "eq_modelo": "Ka"},
             f"/clientes/{cliente_id}")
    assert r.headers["location"].startswith("/ordenes/nueva?equipo_id=")
    equipo_id = int(re.search(r"equipo_id=(\d+)", r.headers["location"]).group(1))
    formulario = dueno.get(f"/ordenes/nueva?equipo_id={equipo_id}").text
    assert "Ford Ka (ZZ999ZZ)" in formulario and "cl_nombre" not in formulario
    r = post(dueno, "/ordenes/nueva", {"equipo_id": str(equipo_id), "falla": "Cambio de aceite"}, "/ordenes/nueva")
    assert r.headers["location"].startswith("/ordenes/")
    assert len(servicios.taller.buscar_ordenes("ZZ999ZZ")) == 1


def test_editar_cliente_queda_en_el_registro(dueno, servicios):
    oid = nueva_orden(dueno)
    cliente_id = servicios.taller.orden(oid)["cliente_id"]
    post(dueno, f"/clientes/{cliente_id}/editar", {"nombre": "María G. de López", "telefono": "351 15 512-3456",
                                                   "avisos": "email", "email": "maria@ejemplo.com"})
    registro = dueno.get("/registro").text
    assert "editó el cliente" in registro and "whatsapp → email" in registro


# ------------------------------------------------------------------ seguridad de las páginas
def test_xss_escapado_en_todas_partes(dueno, servicios):
    malicioso = "<script>alert(1)</script>"
    oid = nueva_orden(dueno, nombre=f"Juan {malicioso}")
    post(dueno, f"/ordenes/{oid}/editar", {"falla": malicioso, "observaciones": malicioso, "diagnostico": malicioso})
    for ruta in (f"/ordenes/{oid}", "/ordenes", "/", "/clientes", "/registro"):
        texto = dueno.get(ruta).text
        assert "<script>" not in texto, ruta
    assert "&lt;script&gt;" in dueno.get(f"/ordenes/{oid}").text


def test_encabezados_de_seguridad(dueno):
    r = dueno.get("/")
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store"
    assert '<meta name="viewport"' in r.text and '<html lang="es">' in r.text


def test_errores_amables(dueno):
    r = dueno.get("/ordenes/99999")
    assert r.status_code == 404 and "No existe esa orden" in r.text and "Traceback" not in r.text
    assert dueno.get("/no-existe").status_code == 404
    r = dueno.get("/ordenes/abc")
    assert r.status_code == 422 and "Datos inválidos" in r.text
    r = post(dueno, "/ordenes/99999/estado", {"nuevo": "listo"})
    assert r.status_code == 404


def test_cuerpo_demasiado_grande(dueno):
    csrf = csrf_de(dueno)
    r = dueno.post("/clientes", data={"csrf": csrf, "nombre": "x" * 2_000_000})
    assert r.status_code == 413


def test_busqueda_y_tablero(dueno, servicios):
    oid = nueva_orden(dueno, nombre="José Pérez", patente="KJH 432")
    assert f"OT-{oid:05d}" in dueno.get("/ordenes?q=perez").text
    assert f"OT-{oid:05d}" in dueno.get("/ordenes?q=kjh432").text
    assert "No se encontraron" in dueno.get("/ordenes?q=nadie").text
    tablero = dueno.get("/").text
    assert "Tablero del día" in tablero and "1 ingresaron hoy" in tablero
    assert "Esperando respuesta" not in tablero


# ------------------------------------------------------------------ PDF y Excel
def test_pdfs(dueno, anonimo, servicios):
    oid = nueva_orden(dueno, nombre="Ñandú Pérez")
    post(dueno, f"/ordenes/{oid}/estado", {"nuevo": "en_diagnostico"})
    post(dueno, f"/ordenes/{oid}/items", {"tipo": "repuesto", "descripcion": "Pastillas <b>", "cantidad": "1",
                                          "precio": "38.000"})
    for ruta in (f"/ordenes/{oid}/presupuesto.pdf", f"/ordenes/{oid}/orden.pdf"):
        r = dueno.get(ruta)
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content[:5] == b"%PDF-"
    post(dueno, f"/ordenes/{oid}/enviar-presupuesto")
    token = _token_del_aviso(servicios)
    assert anonimo.get(f"/p/{token}/presupuesto.pdf").content[:5] == b"%PDF-"
    assert anonimo.get("/p/otro/presupuesto.pdf").status_code == 404


def test_excel_con_formula_maliciosa(dueno, servicios):
    oid = nueva_orden(dueno, nombre='=HYPERLINK("http://malo.com","clic")')
    post(dueno, f"/ordenes/{oid}/estado", {"nuevo": "en_diagnostico"})
    post(dueno, f"/ordenes/{oid}/items", {"tipo": "repuesto", "descripcion": "=1+1", "cantidad": "2", "precio": "1.500,50"})
    r = dueno.get("/exportar.xlsx")
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    libro = load_workbook(io.BytesIO(r.content))
    hoja = libro["Órdenes"]
    fila = [c for c in hoja[2]]
    nombres = [c.value for c in hoja[1]]
    cliente = fila[nombres.index("Cliente")]
    assert cliente.data_type == "s" and cliente.value.startswith("=HYPERLINK")
    assert float(fila[nombres.index("Total")].value) == pytest.approx(3631.21)  # 3001 + 21 % IVA
    assert libro["Ítems"]["C2"].data_type == "s"
    assert "exportó a Excel" in dueno.get("/registro").text


def test_excel_filtrado_por_fecha(dueno, servicios, reloj):
    nueva_orden(dueno)
    r = dueno.get("/exportar.xlsx?desde=2020-01-01&hasta=2020-01-31")
    assert load_workbook(io.BytesIO(r.content))["Órdenes"].max_row == 1
    r = dueno.get("/exportar.xlsx?desde=2026-11-28&hasta=2026-11-28")
    assert load_workbook(io.BytesIO(r.content))["Órdenes"].max_row == 2
