"""Bugs encontrados en la revisión (29-11-2026). Cada prueba se escribió antes del arreglo y fallaba."""

import dataclasses
import io
import json
from datetime import timedelta

import pytest
from openpyxl import load_workbook

from conftest import nueva_orden, post
from taller.negocio import ErrorNegocio, cargar
from taller.ordenes import Actor, ErrorOrden

YO = Actor(1, "Carlos")


def _con_items(s, reloj, patente="AB123CD", tel="3515123456"):
    oid = s.taller.ingreso_rapido({"nombre": "María González", "telefono": tel},
                                  {"patente": patente, "marca": "VW", "modelo": "Gol"}, "Hace ruido", "",
                                  {"km": "84.300"}, YO, reloj())
    s.taller.cambiar_estado(oid, "en_diagnostico", YO, reloj())
    s.taller.agregar_item(oid, "mano_obra", "Cambio de bujes", "1", 4_500_000, YO, reloj())
    return oid


def test_presupuesto_no_se_manda_solo_si_no_esta_en_avisar_en(dueno, servicios):
    """Bug: con 'presupuestado' fuera de avisar_en, en modo real igual se mandaba (y se cobraba) el WhatsApp,
    mientras la página decía 'copiá el link y mandáselo'."""
    s = servicios
    s.notificador.negocio = dataclasses.replace(s.negocio, avisar_en=("listo",))
    s.notificador.simulado = False
    oid = nueva_orden(dueno)
    post(dueno, f"/ordenes/{oid}/estado", {"nuevo": "en_diagnostico"}, f"/ordenes/{oid}")
    post(dueno, f"/ordenes/{oid}/items", {"tipo": "mano_obra", "descripcion": "Bujes", "cantidad": "1",
                                          "precio": "45.000"}, f"/ordenes/{oid}")
    r = post(dueno, f"/ordenes/{oid}/enviar-presupuesto", desde=f"/ordenes/{oid}")
    assert r.status_code == 303
    assert s.notificador.whatsapp.enviados == [] and s.notificador.email.enviados == []
    aviso = s.taller.orden(oid)["avisos"][0]
    assert aviso["estado"] == "sin_destino" and "/p/" in aviso["texto"] and "a mano" in aviso["detalle"]


def test_link_no_sirve_despues_de_la_validez_del_presupuesto(servicios, reloj):
    """Bug: el PDF dice 'válido por 7 días' pero el link (LINK_DIAS=14) dejaba aprobar el día 10 al precio viejo."""
    s = servicios
    assert s.negocio.validez_presupuesto_dias == 7 and s.taller.link_dias == 14
    oid = _con_items(s, reloj)
    token = s.taller.enviar_presupuesto(oid, YO, reloj())
    reloj.momento += timedelta(days=10)
    with pytest.raises(ErrorOrden, match="venció"):
        s.taller.decision_cliente(token, True, "", reloj())
    assert s.taller.orden(oid)["estado"] == "presupuestado"


@pytest.mark.parametrize("q", ["0351 15 512-3456", "351 15 5123456", "+54 9 351 512-3456", "5123456"])
def test_busqueda_por_telefono_como_lo_escribe_la_gente(servicios, reloj, q):
    """Bug: el teléfono se guarda 5493515123456; buscar '0351 15 512-3456' (con 0 y 15) no encontraba nada."""
    s = servicios
    oid = _con_items(s, reloj)
    assert [o["id"] for o in s.taller.buscar_ordenes(q)] == [oid]
    assert len(s.taller.buscar_clientes(q)) == 1


def test_iva_por_defecto_tiene_que_ser_uno_valido(tmp_path, config):
    """Bug: iva_por_defecto "15" se aceptaba; después el selector no lo mostraba y 'Cambiar IVA' no volvía a él."""
    datos = json.loads(config.negocio_archivo.read_text(encoding="utf-8"))
    datos["iva_por_defecto"] = "15"
    ruta = tmp_path / "n.json"
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    with pytest.raises(ErrorNegocio, match="iva_por_defecto"):
        cargar(ruta)


def test_editar_orden_deja_antes_y_despues_en_el_registro(servicios, reloj):
    """Bug: el README promete 'el antes y el después', pero editar la orden guardaba solo 'editó los datos'."""
    s = servicios
    oid = _con_items(s, reloj)
    s.taller.editar_orden(oid, "Hace ruido al frenar", "", "Bujes gastados", {"km": "84.500"}, YO, reloj())
    detalle = s.taller.orden(oid)["historial"][0]["detalle"]
    assert "Hace ruido → Hace ruido al frenar" in detalle and "84300 → 84500" in detalle
    assert "Bujes gastados" in detalle


def test_editar_equipo_deja_antes_y_despues(servicios, reloj):
    s = servicios
    oid = _con_items(s, reloj)
    eq = s.taller.orden(oid)["equipo_id"]
    s.taller.editar_equipo(eq, {"patente": "AB123CE", "marca": "VW", "modelo": "Gol"}, YO, reloj())
    detalle = s.taller.registro()[0]["detalle"]
    assert "AB123CD → AB123CE" in detalle


def test_item_con_subtotal_absurdo_no_rompe_la_aprobacion(servicios, reloj):
    """Bug: cantidad 999999 x $ 1.000 millones pasaba; al aprobar, el total no entraba en un INTEGER de SQLite (500)."""
    s = servicios
    oid = _con_items(s, reloj)
    with pytest.raises(ErrorOrden, match="demasiado grande"):
        s.taller.agregar_item(oid, "repuesto", "Error de tipeo", "999999", 100_000_000_000, YO, reloj())


def test_campos_numericos_salen_como_numero_en_excel_y_con_miles_en_el_pdf(dueno, servicios, reloj):
    """Bug: los km se exportaban como texto (Excel no los suma) y el PDF mostraba '84300' en vez de '84.300'."""
    s = servicios
    oid = _con_items(s, reloj)
    hoja = load_workbook(io.BytesIO(dueno.get("/exportar.xlsx").content))["Órdenes"]
    columna = [c.value for c in hoja[1]].index("Kilómetros al ingresar")
    assert hoja.cell(row=2, column=columna + 1).value == 84300
    from taller.documentos import _datos_orden
    assert ["Kilómetros al ingresar", "84.300"] in _datos_orden(s.taller.orden(oid), s.negocio)
