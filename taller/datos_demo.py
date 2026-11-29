"""Datos de ejemplo para mostrar el sistema (clientes, vehículos y órdenes en todos los estados).

    .venv/Scripts/python.exe -m taller.datos_demo

Crea los usuarios 'dueno' (clave dueno1234) y 'empleado' (clave empleado1234). SOLO para la demo: en un sistema
real se usa DUENO_USUARIO / DUENO_CLAVE del .env y se borran estos.
"""

import io
import sys
from datetime import datetime, timedelta

from PIL import Image, ImageDraw

from .formato import monto_a_centavos
from .fotos import procesar_imagen
from .ordenes import Actor
from .servicios import Servicios, armar

USUARIOS_DEMO = [("dueno", "Carlos (dueño)", "dueno", "dueno1234"), ("empleado", "Lucas", "empleado", "empleado1234")]

CLIENTES = [
    # cliente, vehículo, falla, observaciones, km, combustible, estado final, ítems
    ({"nombre": "María González", "telefono": "351 15 512-3456", "email": "maria@ejemplo.com"},
     {"patente": "AB 123 CD", "marca": "Volkswagen", "modelo": "Gol Trend", "anio": "2017", "color": "Gris"},
     "Ruido en el tren delantero al pasar por lomos de burro", "Rayón en puerta trasera izquierda", "84.300", "1/2",
     "aprobado", [("mano_obra", "Cambio de bujes de parrilla", "1", "45.000"),
                  ("repuesto", "Buje de parrilla (par)", "2", "18.500"), ("mano_obra", "Alineación y balanceo", "1", "22.000")]),
    ({"nombre": "Jorge Pereyra", "telefono": "11 5897-3378", "email": ""},
     {"patente": "AC 456 FG", "marca": "Toyota", "modelo": "Hilux", "anio": "2020", "color": "Blanco"},
     "Service de 100.000 km", "", "100.120", "3/4",
     "en_reparacion", [("mano_obra", "Service completo", "1", "60.000"), ("repuesto", "Aceite 5W30 (litros)", "7", "9.800"),
                       ("repuesto", "Filtro de aceite", "1", "14.200"), ("repuesto", "Filtro de aire", "1", "19.900")]),
    ({"nombre": "Lucía Fernández", "telefono": "351 666-7788", "email": "lucia.f@ejemplo.com"},
     {"patente": "AE 789 HJ", "marca": "Fiat", "modelo": "Cronos", "anio": "2022", "color": "Rojo"},
     "Luz de check engine encendida", "Sin observaciones", "35.400", "1/4",
     "presupuestado", [("mano_obra", "Diagnóstico con escáner", "1", "25.000"),
                       ("repuesto", "Sensor de oxígeno", "1", "68.000"), ("mano_obra", "Cambio de sensor", "1", "20.000")]),
    ({"nombre": "Roberto Díaz", "telefono": "+54 9 351 777-8899", "email": ""},
     {"patente": "KJH 432", "marca": "Renault", "modelo": "Kangoo", "anio": "2012", "color": "Blanco"},
     "Pierde agua, recalienta", "Paragolpes delantero flojo", "212.000", "Reserva",
     "listo", [("mano_obra", "Cambio de bomba de agua", "1", "70.000"), ("repuesto", "Bomba de agua", "1", "52.000"),
               ("repuesto", "Líquido refrigerante (litros)", "4", "6.500")]),
    ({"nombre": "Ana Ruiz", "telefono": "351 444-1122", "email": "ana.ruiz@ejemplo.com"},
     {"patente": "AD 321 KL", "marca": "Chevrolet", "modelo": "Onix", "anio": "2019", "color": "Negro"},
     "Frena mal, chilla al frenar", "", "61.000", "1/2",
     "en_diagnostico", [("repuesto", "Pastillas de freno delanteras", "1", "38.000")]),
    ({"nombre": "Pablo Sosa", "telefono": "351 222-3344", "email": ""},
     {"patente": "AF 654 MN", "marca": "Ford", "modelo": "Ranger", "anio": "2021", "color": "Azul"},
     "No arranca en frío", "Vidrio delantero astillado", "48.700", "Lleno", "recibido", []),
    ({"nombre": "Silvia Ortega", "telefono": "351 333-9900", "email": "silvia@ejemplo.com"},
     {"patente": "OPQ 987", "marca": "Peugeot", "modelo": "208", "anio": "2015", "color": "Gris plata"},
     "Cambio de embrague", "", "130.500", "1/2",
     "entregado", [("mano_obra", "Cambio de kit de embrague", "1", "110.000"), ("repuesto", "Kit de embrague", "1", "185.000")]),
    ({"nombre": "Martín Herrera", "telefono": "351 888-1212", "email": ""},
     {"patente": "AA 111 BB", "marca": "Honda", "modelo": "Fit", "anio": "2016", "color": "Blanco"},
     "Aire acondicionado no enfría", "", "90.000", "3/4",
     "rechazado", [("mano_obra", "Carga de gas y búsqueda de pérdida", "1", "48.000"),
                   ("repuesto", "Compresor de A/A", "1", "420.000")]),
]


def _foto_ejemplo(texto: str, color: tuple[int, int, int]) -> tuple[bytes, int, int]:
    img = Image.new("RGB", (800, 600), color)
    dibujo = ImageDraw.Draw(img)
    dibujo.rectangle((120, 220, 680, 470), fill=(40, 40, 40))
    dibujo.ellipse((170, 420, 290, 540), fill=(15, 15, 15))
    dibujo.ellipse((510, 420, 630, 540), fill=(15, 15, 15))
    dibujo.text((30, 30), texto, fill=(255, 255, 255))
    salida = io.BytesIO()
    img.save(salida, "JPEG")
    return procesar_imagen(salida.getvalue(), texto)


def cargar(s: Servicios, ahora: datetime | None = None) -> dict:
    ahora = ahora or s.reloj()
    ids = {}
    for usuario, nombre, rol, clave in USUARIOS_DEMO:
        try:
            ids[usuario] = s.seguridad.crear_usuario(usuario, nombre, rol, clave, ahora)
        except ValueError:
            ids[usuario] = next(u["id"] for u in s.seguridad.usuarios() if u["usuario"] == usuario)
    dueno, empleado = Actor(ids["dueno"], "Carlos (dueño)"), Actor(ids["empleado"], "Lucas")
    t = s.taller
    ordenes = []
    for i, (cliente, vehiculo, falla, obs, km, comb, final, items) in enumerate(CLIENTES):
        # Ingresos escalonados: los primeros hace días, los últimos hoy.
        momento = ahora - timedelta(days=max(1, 8 - i), hours=3) if final != "recibido" else ahora - timedelta(minutes=40)
        if final in ("en_diagnostico",):
            momento = ahora - timedelta(hours=2)
        orden_id = t.ingreso_rapido(cliente, vehiculo, falla, obs, {"km": km, "combustible": comb}, empleado, momento)
        ordenes.append(orden_id)
        s.fotos.guardar(orden_id, [_foto_ejemplo(f"{vehiculo['patente']} frente", (31, 95, 191)),
                                   _foto_ejemplo(f"{vehiculo['patente']} lateral", (26, 127, 55))],
                        empleado, momento, t._anotar)
        if final == "recibido":
            continue
        paso = momento + timedelta(minutes=30)
        t.cambiar_estado(orden_id, "en_diagnostico", empleado, paso)
        for tipo, desc, cant, precio in items:
            t.agregar_item(orden_id, tipo, desc, cant, monto_a_centavos(precio), empleado, paso)
        if final == "en_diagnostico":
            continue
        paso += timedelta(hours=3)
        with s.base.conexion() as c:
            c.execute("UPDATE ordenes SET diagnostico = ? WHERE id = ?", (f"Revisado: {falla.lower()}. Ver detalle.", orden_id))
        token = t.enviar_presupuesto(orden_id, dueno, paso)
        s.notificador.avisar(t.orden(orden_id), "presupuestado", token)
        if final == "presupuestado":
            continue
        paso += timedelta(hours=5)
        if final == "rechazado":
            t.decision_cliente(token, False, "Está muy caro el compresor, lo pienso", paso)
            continue
        t.decision_cliente(token, True, "", paso)
        if final == "aprobado":
            continue
        paso += timedelta(hours=1)
        t.cambiar_estado(orden_id, "en_reparacion", empleado, paso)
        if final == "en_reparacion":
            continue
        paso += timedelta(hours=6)
        t.cambiar_estado(orden_id, "listo", empleado, paso)
        s.notificador.avisar(t.orden(orden_id), "listo")
        if final == "listo":
            continue
        t.cambiar_estado(orden_id, "entregado", dueno, ahora - timedelta(hours=1))
    return {"usuarios": ids, "ordenes": ordenes}


def main() -> None:
    s = armar()
    if s.base.uno("SELECT 1 FROM clientes LIMIT 1"):
        print(f"La base {s.config.base_datos} ya tiene datos: los de ejemplo van en una base nueva "
              "(cambiá BASE_DATOS o borrá ese archivo si era de prueba).")
        sys.exit(1)
    r = cargar(s)
    print(f"Listo: {len(r['ordenes'])} órdenes de ejemplo en {s.config.base_datos}")
    print("Usuarios: dueno / dueno1234 y empleado / empleado1234 (solo para la demo)")


if __name__ == "__main__":
    main()
