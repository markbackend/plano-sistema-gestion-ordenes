import json
from decimal import Decimal

import pytest

from taller.formato import (cantidad, identificador, monto_a_centavos, para_buscar, pesos, telefono_lindo,
                            telefono_whatsapp_ar)
from taller.negocio import ErrorNegocio, cargar


@pytest.mark.parametrize("texto,centavos", [
    ("15000", 1_500_000), ("15.000", 1_500_000), ("$ 1.234,50", 123_450), ("1234,5", 123_450),
    ("1234.50", 123_450), ("1.234.567,89", 123_456_789), ("0", 0), ("12.000", 1_200_000), ("$\xa018.500", 1_850_000),
])
def test_montos_argentinos(texto, centavos):
    assert monto_a_centavos(texto) == centavos


@pytest.mark.parametrize("texto", ["1,234.56", "abc", "", "-100", "1,2,3", "NaN", "1e5", "99999999999"])
def test_montos_invalidos(texto):
    with pytest.raises(ValueError):
        monto_a_centavos(texto)


def test_pesos_formato_local():
    assert pesos(123_456_789) == "$ 1.234.567,89"
    assert pesos(0) == "$ 0,00"
    assert pesos(-15_000) == "-$ 150,00"


@pytest.mark.parametrize("texto", ["011 15 5897-3378", "+54 9 11 5897-3378", "1158973378", "5491158973378",
                                   "(011) 15-5897-3378", "0054 9 11 5897 3378"])
def test_telefonos_buenos_aires(texto):
    assert telefono_whatsapp_ar(texto) == "5491158973378"


def test_telefono_cordoba_y_extranjero():
    assert telefono_whatsapp_ar("351 15 512-3456") == "5493515123456"
    assert telefono_whatsapp_ar("+598 99 123 456") == "59899123456"
    assert telefono_lindo("5493515123456") == "+54 9 351 512-3456"
    assert telefono_lindo("5491158973378") == "+54 9 11 5897-3378"
    assert telefono_lindo("59899123456") == "+59899123456"
    with pytest.raises(ValueError):
        telefono_whatsapp_ar("1234")


def test_identificador_y_busqueda():
    assert identificador(" ab-123 cd ") == "AB123CD"
    assert para_buscar("  José   PÉREZ ") == "jose perez"


def test_cantidades():
    assert cantidad("1,5") == Decimal("1.5")
    for malo in ("0", "-1", "abc", "1,555"):
        with pytest.raises(ValueError):
            cantidad(malo)


def test_negocio_json_de_ejemplo_es_valido(config):
    n = cargar(config.negocio_archivo)
    assert n.campo_identificador.clave == "patente"
    assert n.describir_equipo({"patente": "AB123CD", "marca": "Ford", "modelo": "Ka"}) == "Ford Ka (AB123CD)"


@pytest.mark.parametrize("cambio,mensaje", [
    ({"nombre": ""}, "nombre"),
    ({"avisar_en": ["volando"]}, "avisar_en"),
    ({"iva_por_defecto": "veinte"}, "iva"),
    ({"campos_equipo": [{"clave": "Patente!"}]}, "clave"),
    ({"campos_equipo": [{"clave": "a", "identificador": True}, {"clave": "b", "identificador": True}]}, "identificador"),
])
def test_negocio_json_invalido_da_mensaje_claro(tmp_path, config, cambio, mensaje):
    datos = json.loads(config.negocio_archivo.read_text(encoding="utf-8"))
    datos.update(cambio)
    ruta = tmp_path / "otro.json"
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    with pytest.raises(ErrorNegocio, match=f"(?i){mensaje}"):
        cargar(ruta)


def test_negocio_json_roto(tmp_path):
    ruta = tmp_path / "roto.json"
    ruta.write_text("{nombre: 1", encoding="utf-8")
    with pytest.raises(ErrorNegocio, match="JSON"):
        cargar(ruta)


def test_campos_configurables_validan(config):
    n = cargar(config.negocio_archivo)
    datos = n.limpiar_datos(n.campos_equipo, {"patente": "ab 123 cd", "marca": "Ford", "modelo": "Ka", "anio": "2.017"})
    assert datos["patente"] == "AB123CD" and datos["anio"] == "2017"
    with pytest.raises(ValueError, match="(?i)falta marca"):
        n.limpiar_datos(n.campos_equipo, {"patente": "AB123CD", "modelo": "Ka"})
    with pytest.raises(ValueError, match="Año"):
        n.limpiar_datos(n.campos_equipo, {"patente": "AB123CD", "marca": "F", "modelo": "K", "anio": "dos mil"})
    with pytest.raises(ValueError, match="opción"):
        n.limpiar_datos(n.campos_orden, {"combustible": "Medio"})
