"""Avisos: JSON exacto para Meta, reintentos, canal según el cliente y que un error no se pierda."""

import json

import httpx
import pytest

from taller.avisos import (EmailFalso, ErrorEnvio, Notificador, Plantilla, WhatsAppCloud, WhatsAppFalso,
                           cuerpo_plantilla)
from taller.ordenes import Actor

YO = Actor(1, "Carlos")


def test_cuerpo_de_plantilla_con_boton_url():
    p = Plantilla("5493515123456", "presupuesto_orden", "es_AR", ("María", "OT-00001", "99.221,21"), "tok_123-abc")
    assert cuerpo_plantilla(p) == {
        "messaging_product": "whatsapp", "recipient_type": "individual", "to": "5493515123456", "type": "template",
        "template": {"name": "presupuesto_orden", "language": {"code": "es_AR"}, "components": [
            {"type": "body", "parameters": [{"type": "text", "text": "María"}, {"type": "text", "text": "OT-00001"},
                                            {"type": "text", "text": "99.221,21"}]},
            {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": "tok_123-abc"}]},
        ]}}


def test_parametros_sin_saltos_de_linea_ni_vacios():
    p = Plantilla("549", "estado_orden", "es_AR", ("Ana\n\tRuiz", "", "x"))
    textos = [x["text"] for x in cuerpo_plantilla(p)["template"]["components"][0]["parameters"]]
    assert textos == ["Ana Ruiz", "-", "x"]


def _cliente(respuestas, dormidas):
    cola = list(respuestas)

    def manejar(request: httpx.Request):
        manejar.pedidos.append(request)
        r = cola.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    manejar.pedidos = []
    http = httpx.Client(transport=httpx.MockTransport(manejar))
    return WhatsAppCloud("TOKEN", "123", "v27.0", http=http, dormir=dormidas.append), manejar


def test_whatsapp_real_ok():
    dormidas = []
    wa, manejar = _cliente([httpx.Response(200, json={"messages": [{"id": "wamid.X"}]})], dormidas)
    assert wa.enviar(Plantilla("549", "estado_orden", "es_AR", ("a",))) == "wamid.X"
    pedido = manejar.pedidos[0]
    assert str(pedido.url) == "https://graph.facebook.com/v27.0/123/messages"
    assert pedido.headers["authorization"] == "Bearer TOKEN"
    assert json.loads(pedido.content)["template"]["name"] == "estado_orden"


def test_whatsapp_reintenta_429_respetando_retry_after():
    dormidas = []
    wa, manejar = _cliente([httpx.Response(429, headers={"Retry-After": "3"}, json={"error": {"code": 130429}}),
                            httpx.Response(503), httpx.Response(200, json={"messages": [{"id": "ok"}]})], dormidas)
    assert wa.enviar(Plantilla("549", "estado_orden", "es_AR")) == "ok"
    assert dormidas[0] == 3.0 and len(manejar.pedidos) == 3


def test_whatsapp_400_no_reintenta():
    dormidas = []
    wa, manejar = _cliente([httpx.Response(400, json={"error": {"code": 132001, "message": "Template does not exist"}})],
                           dormidas)
    with pytest.raises(ErrorEnvio) as e:
        wa.enviar(Plantilla("549", "no_existe", "es_AR"))
    assert e.value.codigo == 132001 and len(manejar.pedidos) == 1 and not dormidas


def test_whatsapp_sin_red():
    dormidas = []
    wa, _ = _cliente([httpx.ConnectTimeout("lento")] * 3, dormidas)
    with pytest.raises(ErrorEnvio, match="Sin conexión"):
        wa.enviar(Plantilla("549", "estado_orden", "es_AR"))
    assert len(dormidas) == 2


def _orden(servicios, reloj, **cliente):
    datos = {"nombre": "Ana Ruiz", "telefono": "3514441122", "email": "ana@ejemplo.com", **cliente}
    return servicios.taller.ingreso_rapido(datos, {"patente": "AD321KL", "marca": "Chevrolet", "modelo": "Onix"},
                                           "Frena mal", "", {}, YO, reloj())


@pytest.mark.parametrize("cliente,canal,destino", [
    ({}, "whatsapp", "5493514441122"),
    ({"avisos": "email"}, "email", "ana@ejemplo.com"),
    ({"telefono": ""}, "email", "ana@ejemplo.com"),          # prefiere WhatsApp pero no tiene teléfono
    ({"avisos": "ninguno"}, "-", "-"),
])
def test_canal_segun_el_cliente(servicios, reloj, cliente, canal, destino):
    oid = _orden(servicios, reloj, **cliente)
    r = servicios.notificador.avisar(servicios.taller.orden(oid), "listo")
    aviso = servicios.taller.orden(oid)["avisos"][0]
    assert (aviso["canal"], aviso["destino"]) == (canal, destino)
    assert r["estado"] == ("sin_destino" if canal == "-" else "simulado")
    if canal == "email":
        email = servicios.notificador.email.enviados[-1]
        assert "listo para retirar" in email.texto and "OT-" in email.asunto


def test_texto_del_aviso_no_termina_con_variable(servicios, reloj):
    oid = _orden(servicios, reloj)
    servicios.notificador.avisar(servicios.taller.orden(oid), "en_reparacion")
    texto = servicios.taller.orden(oid)["avisos"][0]["texto"]
    assert texto.startswith("Hola Ana, tu Chevrolet Onix (AD321KL), orden OT-") and "en reparación" in texto
    assert texto.endswith("respondé este mensaje.")


def test_error_de_envio_queda_registrado(servicios, reloj):
    servicios.notificador.whatsapp.fallar = ErrorEnvio("WhatsApp rechazó el mensaje (400, código 131026)", 400, 131026)
    oid = _orden(servicios, reloj)
    r = servicios.notificador.avisar(servicios.taller.orden(oid), "listo")
    aviso = servicios.taller.orden(oid)["avisos"][0]
    assert r["estado"] == "error" and aviso["estado"] == "error" and "131026" in aviso["detalle"]


def test_envio_ok_pero_falla_guardar_resultado_no_es_500(servicios, reloj, monkeypatch):
    """Regla 17: si Meta ya aceptó el mensaje y la base falla al guardar, el aviso queda 'enviando' (sin confirmar)."""
    oid = _orden(servicios, reloj)
    orden = servicios.taller.orden(oid)
    original = servicios.base.conexion
    llamadas = {"n": 0}

    def conexion_que_falla_la_segunda_vez():
        llamadas["n"] += 1
        if llamadas["n"] == 2:
            raise RuntimeError("disco lleno")
        return original()
    monkeypatch.setattr(servicios.base, "conexion", conexion_que_falla_la_segunda_vez)
    r = servicios.notificador.avisar(orden, "listo")
    monkeypatch.setattr(servicios.base, "conexion", original)
    assert r["estado"] == "simulado" and len(servicios.notificador.whatsapp.enviados) == 1
    assert servicios.taller.orden(oid)["avisos"][0]["estado"] == "enviando"


def test_un_error_del_aviso_no_deshace_el_cambio_de_estado(dueno, servicios):
    from conftest import nueva_orden, post
    servicios.notificador.whatsapp.fallar = ErrorEnvio("caído")
    oid = nueva_orden(dueno)
    r = post(dueno, f"/ordenes/{oid}/estado", {"nuevo": "en_diagnostico"}, f"/ordenes/{oid}")
    assert "tipo=ok" in r.headers["location"]
    o = servicios.taller.orden(oid)
    assert o["estado"] == "en_diagnostico" and o["avisos"][0]["estado"] == "error"
    assert "Falló" in dueno.get(f"/ordenes/{oid}").text


def test_estados_que_no_avisan(servicios, reloj, config):
    """negocio.json: avisar_en no incluye 'en_reparacion' (cada mensaje de WhatsApp se paga)."""
    assert servicios.notificador.debe_avisar("listo") and not servicios.notificador.debe_avisar("en_reparacion")


def test_modo_real_sin_credenciales_no_dice_enviado(config, servicios, reloj):
    from taller.avisos import armar_notificador
    config.avisos_modo = "real"
    n = armar_notificador(servicios.base, servicios.negocio, config)
    assert isinstance(n.whatsapp, WhatsAppFalso) and isinstance(n.email, EmailFalso)
    oid = _orden(servicios, reloj)
    assert n.avisar(servicios.taller.orden(oid), "listo")["estado"] == "simulado"
    assert any("no se enviará" in p for p in config.problemas())


def test_notificador_usa_whatsapp_real_cuando_hay_token(config, servicios):
    from taller.avisos import armar_notificador
    config.avisos_modo, config.whatsapp_token, config.whatsapp_phone_number_id = "real", "T", "1"
    n = armar_notificador(servicios.base, servicios.negocio, config)
    assert isinstance(n.whatsapp, WhatsAppCloud) and not n.simulado
    assert isinstance(Notificador(servicios.base, servicios.negocio, config).whatsapp, WhatsAppFalso)
