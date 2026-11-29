"""Demo de punta a punta, sin internet ni cuentas (menos de un minuto).

    .venv/Scripts/python.exe demo.py

Usa una base temporal y avisos simulados. Recorre: login del empleado, ingreso de un vehículo con fotos, diagnóstico,
presupuesto con IVA, envío del link por WhatsApp (simulado), aprobación del cliente desde el link sin cuenta,
reparación, entrega, PDF, búsqueda, tablero y exportación a Excel. Deja los PDF y el Excel en salidas/demo/.
"""

import io
import re
import shutil
import sys
import tempfile
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore", message="Using `httpx` with `starlette.testclient` is deprecated")

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))

from taller.app import crear_app  # noqa: E402
from taller.config import Config  # noqa: E402
from taller.servicios import armar  # noqa: E402


def paso(n: int, texto: str) -> None:
    print(f"\n{n:>2}. {texto}")


def csrf(cliente: TestClient, ruta: str) -> str:
    return re.search(r"name='csrf' value='([^']+)'", cliente.get(ruta).text).group(1)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # consola de Windows: acentos y flechas
    inicio = time.perf_counter()
    temporal = Path(tempfile.mkdtemp(prefix="demo-taller-"))
    salidas = RAIZ / "salidas" / "demo"
    salidas.mkdir(parents=True, exist_ok=True)
    try:
        config = Config(base_datos=temporal / "taller.db", carpeta_fotos=temporal / "fotos",
                        negocio_archivo=RAIZ / "negocio.json", url_publica="https://taller.ejemplo.com")
        s = armar(config, n_scrypt=2**14)
        ahora = s.reloj()
        s.seguridad.crear_usuario("dueno", "Carlos", "dueno", "dueno1234", ahora)
        s.seguridad.crear_usuario("empleado", "Lucas", "empleado", "empleado1234", ahora)
        app = crear_app(s)
        empleado = TestClient(app, follow_redirects=False)
        cliente_final = TestClient(app, follow_redirects=False)  # el cliente del taller, sin cuenta

        paso(1, "El empleado entra al sistema")
        r = empleado.post("/entrar", data={"usuario": "empleado", "clave": "empleado1234"})
        print(f"    respuesta {r.status_code} -> {r.headers['location']} (cookie HttpOnly)")

        paso(2, "Ingresa un vehículo: cliente nuevo + vehículo + orden en un solo formulario")
        r = empleado.post("/ordenes/nueva", data={
            "csrf": csrf(empleado, "/ordenes/nueva"), "cl_nombre": "María González", "cl_telefono": "351 15 512-3456",
            "eq_patente": "ab 123 cd", "eq_marca": "Volkswagen", "eq_modelo": "Gol Trend", "eq_anio": "2017",
            "or_km": "84.300", "or_combustible": "1/2", "falla": "Ruido en el tren delantero al pasar lomos de burro",
            "observaciones": "Rayón en puerta trasera izquierda"})
        oid = int(r.headers["location"].split("/ordenes/")[1].split("?")[0])
        o = s.taller.orden(oid)
        print(f"    {o['numero']}: {o['equipo_texto']} de {o['cliente']['nombre']} (tel. guardado {o['cliente']['telefono']})")

        paso(3, "Sube 2 fotos de recepción desde el celular (se borra la ubicación GPS y se achican)")
        fotos = []
        for color in ((31, 95, 191), (26, 127, 55)):
            b = io.BytesIO()
            Image.new("RGB", (4000, 3000), color).save(b, "JPEG")
            fotos.append(("fotos", (f"IMG_{len(fotos)}.jpg", b.getvalue(), "image/jpeg")))
        r = empleado.post(f"/ordenes/{oid}/fotos", data={"csrf": csrf(empleado, f"/ordenes/{oid}")}, files=fotos)
        print("    " + [f"{f['ancho']}x{f['alto']} px, {f['bytes'] // 1024} KB" for f in s.taller.orden(oid)["fotos"]].__str__())

        paso(4, "Diagnóstico y presupuesto (mano de obra + repuestos, IVA 21 %)")
        token_csrf = csrf(empleado, f"/ordenes/{oid}")
        empleado.post(f"/ordenes/{oid}/estado", data={"csrf": token_csrf, "nuevo": "en_diagnostico"})
        for tipo, desc, cant, precio in (("mano_obra", "Cambio de bujes de parrilla", "1", "45.000"),
                                         ("repuesto", "Buje de parrilla", "2", "18.500"),
                                         ("mano_obra", "Alineación y balanceo", "1", "22.000")):
            empleado.post(f"/ordenes/{oid}/items", data={"csrf": token_csrf, "tipo": tipo, "descripcion": desc,
                                                         "cantidad": cant, "precio": precio})
        r = empleado.post(f"/ordenes/{oid}/items", data={"csrf": token_csrf, "tipo": "repuesto", "descripcion": "Mal",
                                                         "cantidad": "1", "precio": "1,234.50"})
        print("    precio '1,234.50' rechazado por ambiguo:", "tipo=error" in r.headers["location"])
        t = s.taller.orden(oid)["totales"]
        from taller.formato import pesos
        print(f"    mano de obra {pesos(t['mano_obra'])} + repuestos {pesos(t['repuestos'])} + IVA {pesos(t['iva'])} "
              f"= TOTAL {pesos(t['total'])}")

        paso(5, "Envía el presupuesto: el cliente recibe un WhatsApp (plantilla) con el link único")
        empleado.post(f"/ordenes/{oid}/enviar-presupuesto", data={"csrf": token_csrf})
        plantilla = s.notificador.whatsapp.enviados[-1]
        print(f"    plantilla '{plantilla.nombre}' a {plantilla.para}, variables {plantilla.parametros}")
        link = f"/p/{plantilla.parametro_boton}"
        print(f"    link: {config.url_publica}{link[:14]}...")

        paso(6, "El cliente abre el link en su celular (sin cuenta) y aprueba")
        pagina = cliente_final.get(link).text
        print("    ve el total:", pesos(t["total"]) in pagina, "| ve el botón Aprobar:", "Aprobar presupuesto" in pagina)
        cliente_final.post(link, data={"decision": "aprobar", "comentario": "Dale, gracias"})
        r = cliente_final.post(link, data={"decision": "rechazar"})
        print("    un segundo clic (rechazar) no cambia nada:", s.taller.orden(oid)["decision"])

        paso(7, "Reparación, listo y entrega (el dueño entrega)")
        dueno = TestClient(app, follow_redirects=False)
        dueno.post("/entrar", data={"usuario": "dueno", "clave": "dueno1234"})
        for nuevo in ("en_reparacion", "listo", "entregado"):
            r = dueno.post(f"/ordenes/{oid}/estado", data={"csrf": csrf(dueno, f"/ordenes/{oid}"), "nuevo": nuevo})
        o = s.taller.orden(oid)
        print(f"    estado final: {o['estado']}")
        print("    avisos al cliente:")
        for a in reversed(o["avisos"]):
            print(f"      [{a['estado']}] {a['texto'][:110]}")

        paso(8, "Historial de la orden (quién hizo cada cambio)")
        for h in reversed(o["historial"]):
            print(f"      {h['actor']:<15} {h['accion']}: {h['detalle'][:70]}")

        paso(9, "PDF del presupuesto y de la orden, búsqueda, tablero y Excel")
        (salidas / "presupuesto.pdf").write_bytes(dueno.get(f"/ordenes/{oid}/presupuesto.pdf").content)
        (salidas / "orden.pdf").write_bytes(dueno.get(f"/ordenes/{oid}/orden.pdf").content)
        print("    búsqueda por patente 'AB123CD':", o["numero"] in dueno.get("/ordenes?q=AB123CD").text)
        print("    búsqueda por nombre sin acento 'gonzalez':", o["numero"] in dueno.get("/ordenes?q=gonzalez").text)
        print("    tablero:", re.search(r"\d+ entregadas hoy", dueno.get("/").text).group(0))
        excel = dueno.get("/exportar.xlsx").content
        (salidas / "ordenes.xlsx").write_bytes(excel)
        hoja = load_workbook(io.BytesIO(excel))["Órdenes"]
        print(f"    Excel: {hoja.max_row - 1} orden(es), columnas: {', '.join(str(c.value) for c in hoja[1][:5])}...")
        print(f"    archivos en {salidas}")

        paso(10, "Seguridad: el empleado no ve usuarios ni registro; sin sesión redirige al login")
        print("    empleado en /usuarios:", empleado.get("/usuarios").status_code,
              "| anónimo en /ordenes:", TestClient(app, follow_redirects=False).get("/ordenes").status_code)
        print(f"\nDemo completa en {time.perf_counter() - inicio:.1f} s")
    finally:
        shutil.rmtree(temporal, ignore_errors=True)


if __name__ == "__main__":
    main()
