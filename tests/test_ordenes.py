"""Reglas del negocio sin pasar por la web: estados, presupuesto, link, totales, concurrencia."""

import threading
from datetime import timedelta
from decimal import Decimal

import pytest

from conftest import tel_de
from taller.ordenes import Actor, ErrorOrden, NoEncontrado, calcular_totales

YO = Actor(1, "Carlos")


def _orden(s, reloj, patente="AB123CD", items=True):
    tel = "3515123456" if patente == "AB123CD" else tel_de(patente)
    oid = s.taller.ingreso_rapido({"nombre": "María González", "telefono": tel},
                                  {"patente": patente, "marca": "VW", "modelo": "Gol"}, "Hace ruido", "", {}, YO, reloj())
    if items:
        s.taller.cambiar_estado(oid, "en_diagnostico", YO, reloj())
        s.taller.agregar_item(oid, "mano_obra", "Cambio de bujes", "1,5", 3_000_000, YO, reloj())
        s.taller.agregar_item(oid, "repuesto", "Buje", "2", 1_850_000, YO, reloj())
    return oid


def test_totales_con_y_sin_iva():
    items = [{"tipo": "mano_obra", "cantidad": "1.5", "precio": 3_000_000},
             {"tipo": "repuesto", "cantidad": "2", "precio": 1_850_050}]
    t = calcular_totales(items, Decimal("21"))
    assert (t["mano_obra"], t["repuestos"], t["neto"]) == (4_500_000, 3_700_100, 8_200_100)
    assert t["iva"] == 1_722_021 and t["total"] == 9_922_121   # 21 % de 82.001,00 = 17.220,21
    assert calcular_totales(items, Decimal("0"))["total"] == 8_200_100
    assert calcular_totales([{"tipo": "repuesto", "cantidad": "1", "precio": 1}], Decimal("10.5"))["iva"] == 0


def test_flujo_completo_y_registro(servicios, reloj):
    s = servicios
    oid = _orden(s, reloj)
    token = s.taller.enviar_presupuesto(oid, YO, reloj())
    o = s.taller.orden(oid)
    assert o["estado"] == "presupuestado" and o["decision"] == "pendiente" and not o["editable"]
    assert token not in str(o)  # el token no queda guardado, solo su hash
    s.taller.decision_cliente(token, True, "Dale", reloj())
    for nuevo in ("en_reparacion", "listo", "entregado"):
        s.taller.cambiar_estado(oid, nuevo, YO, reloj())
    o = s.taller.orden(oid)
    assert o["estado"] == "entregado" and o["entregada"] and o["total_aprobado"] == o["totales"]["total"]
    acciones = [h["accion"] for h in reversed(o["historial"])]
    assert acciones[:3] == ["abrió la orden", "cambió el estado", "agregó un ítem"]
    assert "aprobó el presupuesto" in acciones
    assert any(h["actor"] == "Cliente (link)" for h in o["historial"])


@pytest.mark.parametrize("desde,hacia", [("recibido", "listo"), ("recibido", "entregado"), ("recibido", "en_reparacion"),
                                         ("recibido", "aprobado"), ("recibido", "presupuestado")])
def test_transiciones_invalidas(servicios, reloj, desde, hacia):
    oid = _orden(servicios, reloj, items=False)
    with pytest.raises(ErrorOrden):
        servicios.taller.cambiar_estado(oid, hacia, YO, reloj())
    assert servicios.taller.orden(oid)["estado"] == desde


def test_presupuesto_congelado_despues_de_enviar(servicios, reloj):
    s = servicios
    oid = _orden(s, reloj)
    s.taller.enviar_presupuesto(oid, YO, reloj())
    with pytest.raises(ErrorOrden, match="Rehacer|diagnóstico"):
        s.taller.agregar_item(oid, "repuesto", "Otro", "1", 100, YO, reloj())
    with pytest.raises(ErrorOrden):
        s.taller.cambiar_iva(oid, "0", YO, reloj())


def test_no_se_envia_presupuesto_vacio(servicios, reloj):
    oid = _orden(servicios, reloj, items=False)
    servicios.taller.cambiar_estado(oid, "en_diagnostico", YO, reloj())
    with pytest.raises(ErrorOrden, match="al menos un ítem"):
        servicios.taller.enviar_presupuesto(oid, YO, reloj())


def test_link_vencido_reemplazado_y_de_un_solo_uso(servicios, reloj):
    s = servicios
    oid = _orden(s, reloj)
    viejo = s.taller.enviar_presupuesto(oid, YO, reloj())
    nuevo = s.taller.enviar_presupuesto(oid, YO, reloj())  # "Generar link nuevo"
    with pytest.raises(NoEncontrado):
        s.taller.decision_cliente(viejo, True, "", reloj())
    reloj.momento += timedelta(days=15)
    with pytest.raises(ErrorOrden, match="venció"):
        s.taller.decision_cliente(nuevo, True, "", reloj())
    reloj.momento -= timedelta(days=15)
    s.taller.decision_cliente(nuevo, False, "Muy caro", reloj())
    with pytest.raises(ErrorOrden, match="ya fue respondido"):
        s.taller.decision_cliente(nuevo, True, "", reloj())
    assert s.taller.orden(oid)["decision"] == "rechazado"


def test_rechazado_se_devuelve_sin_reparar_o_se_rehace(servicios, reloj):
    s = servicios
    oid = _orden(s, reloj)
    token = s.taller.enviar_presupuesto(oid, YO, reloj())
    with pytest.raises(ErrorOrden, match="rechazó"):
        s.taller.cambiar_estado(oid, "listo", YO, reloj())  # pendiente: todavía no se puede devolver
    s.taller.decision_cliente(token, False, "", reloj())
    s.taller.cambiar_estado(oid, "en_diagnostico", YO, reloj())  # rehacer
    o = s.taller.orden(oid)
    assert o["editable"] and o["decision"] == "" and o["token_hash"] is None
    with pytest.raises(NoEncontrado):
        s.taller.decision_cliente(token, True, "", reloj())


def test_rehacer_en_reparacion_pide_aprobacion_de_nuevo(servicios, reloj):
    s = servicios
    oid = _orden(s, reloj)
    s.taller.decision_cliente(s.taller.enviar_presupuesto(oid, YO, reloj()), True, "", reloj())
    s.taller.cambiar_estado(oid, "en_reparacion", YO, reloj())
    s.taller.cambiar_estado(oid, "en_diagnostico", YO, reloj(), "apareció pérdida de aceite")
    o = s.taller.orden(oid)
    assert o["total_aprobado"] is None and o["decision"] == ""
    assert "pérdida de aceite" in o["historial"][0]["detalle"]


def test_patente_repetida_y_orden_abierta_duplicada(servicios, reloj):
    s = servicios
    oid = _orden(s, reloj, items=False)
    with pytest.raises(ErrorOrden, match="ya está cargada"):
        s.taller.ingreso_rapido({"nombre": "Otro", "telefono": "3515550000"},
                                {"patente": "ab-123-cd", "marca": "X", "modelo": "Y"}, "falla", "", {}, YO, reloj())
    # la transacción entera se deshizo: no quedó el cliente "Otro" suelto
    assert not s.taller.buscar_clientes("Otro")
    equipo_id = s.taller.orden(oid)["equipo_id"]
    with pytest.raises(ErrorOrden, match="orden abierta"):
        s.taller.crear_orden(equipo_id, "otra falla", "", {}, YO, reloj())


def test_cliente_duplicado_por_telefono_o_email(servicios, reloj):
    s = servicios
    s.taller.crear_cliente({"nombre": "María González", "telefono": "351 15 512-3456", "email": "m@ejemplo.com"},
                           YO, reloj())
    with pytest.raises(ErrorOrden, match="Ya hay un cliente con ese teléfono: María González"):
        s.taller.crear_cliente({"nombre": "Maria Gonzalez", "telefono": "+54 9 351 512 3456"}, YO, reloj())
    with pytest.raises(ErrorOrden, match="email"):
        s.taller.crear_cliente({"nombre": "Otra", "email": "M@Ejemplo.com"}, YO, reloj())
    otro = s.taller.crear_cliente({"nombre": "José", "telefono": "3514441122"}, YO, reloj())
    with pytest.raises(ErrorOrden, match="teléfono"):
        s.taller.editar_cliente(otro, {"nombre": "José", "telefono": "3515123456"}, YO, reloj())
    s.taller.editar_cliente(otro, {"nombre": "José Pérez", "telefono": "3514441122"}, YO, reloj())  # el suyo: ok


def test_cliente_necesita_contacto(servicios, reloj):
    with pytest.raises(ErrorOrden, match="teléfono o un email"):
        servicios.taller.crear_cliente({"nombre": "Sin Datos"}, YO, reloj())
    with pytest.raises(ErrorOrden, match="Email"):
        servicios.taller.crear_cliente({"nombre": "Mal Mail", "email": "no-es-mail"}, YO, reloj())


def test_busquedas(servicios, reloj):
    s = servicios
    oid = _orden(s, reloj, items=False)
    s.taller.ingreso_rapido({"nombre": "José Pérez", "telefono": "11 5897-3378"},
                            {"patente": "KJH432", "marca": "Fiat", "modelo": "Uno"}, "No arranca", "", {}, YO, reloj())
    assert [o["cliente_nombre"] for o in s.taller.buscar_ordenes("jose perez")] == ["José Pérez"]
    assert [o["cliente_nombre"] for o in s.taller.buscar_ordenes("PÉREZ")] == ["José Pérez"]
    assert len(s.taller.buscar_ordenes("kjh 432")) == 1
    assert len(s.taller.buscar_ordenes("5897-3378")) == 1
    assert s.taller.buscar_ordenes(f"OT-{oid:05d}")[0]["id"] == oid
    assert s.taller.buscar_ordenes("%") == [] and s.taller.buscar_ordenes("_") == []  # comodines escapados
    assert len(s.taller.buscar_clientes("KJH432")) == 1


def test_lista_con_limite_y_paginada(servicios, reloj):
    for i in range(7):
        _orden(servicios, reloj, patente=f"AA{i:03d}BB", items=False)
    primera = servicios.taller.buscar_ordenes(limite=5)
    segunda = servicios.taller.buscar_ordenes(antes_de=primera[-1]["id"], limite=5)
    ids = [o["id"] for o in primera + segunda]
    assert len(ids) == 7 and len(set(ids)) == 7 and ids == sorted(ids, reverse=True)


def test_aprobar_y_rehacer_a_la_vez_no_rompe_el_estado(servicios, reloj):
    """El cliente aprueba justo cuando el dueño rehace: gana uno, el otro recibe un error claro."""
    s = servicios
    for _ in range(5):
        oid = _orden(s, reloj, patente=f"CC{_}DD")
        token = s.taller.enviar_presupuesto(oid, YO, reloj())
        resultados, barrera = [], threading.Barrier(2)

        def aprobar():
            barrera.wait()
            try:
                s.taller.decision_cliente(token, True, "", reloj())
                resultados.append("aprobado")
            except ErrorOrden:
                resultados.append("error")

        def rehacer():
            barrera.wait()
            try:
                s.taller.cambiar_estado(oid, "en_diagnostico", YO, reloj())
                resultados.append("rehecho")
            except ErrorOrden:
                resultados.append("error")
        hilos = [threading.Thread(target=aprobar), threading.Thread(target=rehacer)]
        [h.start() for h in hilos]
        [h.join() for h in hilos]
        o = s.taller.orden(oid)
        # Estado coherente: si quedó aprobado tiene total; si se rehízo, no hay decisión ni link.
        if o["estado"] == "aprobado":
            assert o["total_aprobado"] == o["totales"]["total"]
        else:
            assert o["estado"] == "en_diagnostico" and o["decision"] == "" and o["token_hash"] is None
        s.taller.cambiar_estado(oid, "en_diagnostico", YO, reloj()) if o["estado"] == "aprobado" else None


def test_tablero_del_dia(servicios, reloj):
    s = servicios
    a = _orden(s, reloj, "AA111AA")
    b = _orden(s, reloj, "BB222BB")
    s.taller.decision_cliente(s.taller.enviar_presupuesto(a, YO, reloj()), True, "", reloj())
    s.taller.decision_cliente(s.taller.enviar_presupuesto(b, YO, reloj()), False, "", reloj())
    t = s.taller.tablero(reloj())
    assert [o["id"] for o in t["para_empezar"]] == [a]
    assert [o["id"] for o in t["rechazados"]] == [b]
    assert len(t["ingresaron_hoy"]) == 2
    assert t["aprobado_mes"] == s.taller.orden(a)["totales"]["total"]


def test_dia_en_hora_argentina(servicios, reloj):
    """Una orden de las 23:30 de Buenos Aires (02:30 UTC del día siguiente) es de 'hoy' en Argentina."""
    s = servicios
    reloj.momento = reloj.momento.replace(hour=2, minute=30) + timedelta(days=1)  # 29/11 02:30 UTC = 28/11 23:30 AR
    _orden(s, reloj, items=False)
    t = s.taller.tablero(reloj())
    assert str(t["hoy"]) == "2026-11-28" and len(t["ingresaron_hoy"]) == 1
