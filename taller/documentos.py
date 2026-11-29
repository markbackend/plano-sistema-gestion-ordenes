"""PDF del presupuesto y de la orden (reportlab) y exportación a Excel (openpyxl)."""

import io
from datetime import timedelta
from decimal import Decimal
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .formato import (NOMBRE_DECISION, NOMBRE_ESTADO, NOMBRE_TIPO_ITEM, cantidad_texto, de_texto, fecha_local,
                      miles, pesos, telefono_lindo)
from .negocio import Negocio

AZUL = colors.HexColor("#1f5fbf")
GRIS = colors.HexColor("#5b6470")


def _p(texto, estilo) -> Paragraph:
    """Paragraph interpreta etiquetas tipo HTML: el texto del usuario se escapa siempre."""
    return Paragraph(escape(str(texto or "")).replace("\n", "<br/>"), estilo)


def _estilos():
    base = getSampleStyleSheet()
    return {
        "titulo": ParagraphStyle("titulo", parent=base["Title"], fontSize=16, textColor=AZUL, alignment=0, spaceAfter=2),
        "normal": ParagraphStyle("normal", parent=base["Normal"], fontSize=9.5, leading=13),
        "chico": ParagraphStyle("chico", parent=base["Normal"], fontSize=8, leading=10, textColor=GRIS),
        "sub": ParagraphStyle("sub", parent=base["Heading3"], fontSize=11, spaceBefore=8, spaceAfter=4),
        "derecha": ParagraphStyle("derecha", parent=base["Normal"], fontSize=9.5, alignment=2),
    }


def _encabezado(negocio: Negocio, titulo: str, numero: str, fecha: str, e) -> list:
    datos_negocio = " · ".join(x for x in (negocio.direccion, negocio.telefono, negocio.email) if x)
    cuit = f"CUIT {negocio.cuit}" if negocio.cuit else ""
    tabla = Table([[_p(negocio.nombre, e["titulo"]), _p(f"{titulo}\n{numero}\n{fecha}", e["derecha"])],
                   [_p(datos_negocio, e["chico"]), _p(cuit, e["chico"])]], colWidths=[120 * mm, 60 * mm])
    tabla.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 1), (-1, 1), 1.5, AZUL),
                               ("BOTTOMPADDING", (0, 1), (-1, 1), 6)]))
    return [tabla, Spacer(1, 6)]


def _datos_cliente(o: dict, negocio: Negocio, e) -> Table:
    cl = o["cliente"]
    contacto = " · ".join(x for x in (telefono_lindo(cl["telefono"]), cl["email"]) if x)
    equipo = [f"{c.etiqueta}: {o['equipo']['datos'].get(c.clave)}" for c in negocio.campos_equipo
              if o["equipo"]["datos"].get(c.clave)]
    filas = [[_p("Cliente", e["chico"]), _p(negocio.nombre_equipo, e["chico"])],
             [_p(f"{cl['nombre']}\n{contacto}" + (f"\nDoc.: {cl['documento']}" if cl["documento"] else ""), e["normal"]),
              _p("\n".join(equipo), e["normal"])]]
    t = Table(filas, colWidths=[90 * mm, 90 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOX", (0, 0), (-1, -1), 0.5, colors.lightgrey),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f7f8fa"))]))
    return t


def _tabla_items(o: dict, e) -> list:
    filas = [["Tipo", "Descripción", "Cant.", "Precio unit.", "Subtotal"]]
    for it in o["items"]:
        filas.append([NOMBRE_TIPO_ITEM[it["tipo"]], _p(it["descripcion"], e["normal"]), cantidad_texto(it["cantidad"]),
                      pesos(it["precio"]), pesos(it["subtotal"])])
    if len(filas) == 1:
        filas.append(["", "Sin ítems cargados", "", "", ""])
    t = o["totales"]
    resumen = [["", "", "", "Mano de obra", pesos(t["mano_obra"])], ["", "", "", "Repuestos", pesos(t["repuestos"])]]
    if t["iva_porcentaje"]:
        resumen += [["", "", "", "Subtotal", pesos(t["neto"])],
                    ["", "", "", f"IVA {cantidad_texto(t['iva_porcentaje'])} %", pesos(t["iva"])]]
    resumen.append(["", "", "", "TOTAL", pesos(t["total"])])
    tabla = Table(filas + resumen, colWidths=[24 * mm, 80 * mm, 14 * mm, 30 * mm, 32 * mm], repeatRows=1)
    n = len(filas)
    tabla.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), AZUL), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (2, 0), (-1, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 1), (-1, n - 1), 0.25, colors.lightgrey),
        ("LINEABOVE", (3, n), (-1, n), 0.8, colors.black),
        ("FONTNAME", (3, -1), (-1, -1), "Helvetica-Bold"), ("FONTSIZE", (3, -1), (-1, -1), 11),
    ]))
    return [tabla]


def pdf_presupuesto(o: dict, negocio: Negocio, zona: ZoneInfo) -> bytes:
    e = _estilos()
    salida = io.BytesIO()
    doc = SimpleDocTemplate(salida, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm,
                            bottomMargin=14 * mm, title=f"Presupuesto {o['numero']}", author=negocio.nombre)
    fecha = o["presupuesto_enviado"] or o["actualizada"]
    historia = _encabezado(negocio, "PRESUPUESTO", o["numero"], fecha_local(fecha, zona, False), e)
    historia += [_datos_cliente(o, negocio, e), Spacer(1, 8)]
    historia += [_p("Falla reportada", e["sub"]), _p(o["falla"], e["normal"])]
    if o["diagnostico"]:
        historia += [_p("Diagnóstico", e["sub"]), _p(o["diagnostico"], e["normal"])]
    historia += [_p("Detalle", e["sub"])] + _tabla_items(o, e) + [Spacer(1, 8)]
    vence = de_texto(fecha) + timedelta(days=negocio.validez_presupuesto_dias)
    notas = [f"Presupuesto válido por {negocio.validez_presupuesto_dias} días (hasta el "
             f"{vence.astimezone(zona).strftime('%d/%m/%Y')}). Montos en pesos argentinos."]
    if not o["totales"]["iva_porcentaje"]:
        notas.append("Precios sin IVA.")
    if negocio.pie_presupuesto:
        notas.append(negocio.pie_presupuesto)
    if o["decision"] in ("aprobado", "rechazado"):
        notas.append(f"{NOMBRE_DECISION[o['decision']]} el {fecha_local(o['decision_fecha'], zona)}"
                     + (f": {o['decision_comentario']}" if o["decision_comentario"] else "."))
    historia += [_p(n, e["chico"]) for n in notas]
    doc.build(historia)
    return salida.getvalue()


def _datos_orden(o: dict, negocio: Negocio) -> list[list[str]]:
    """Campos de la orden para el PDF: los numéricos con punto de miles (84.300 km), igual que en la página."""
    filas = []
    for c in negocio.campos_orden:
        valor = o["datos"].get(c.clave) or ""
        filas.append([c.etiqueta, (miles(valor) if c.tipo == "numero" else valor) if valor else "-"])
    return filas


def pdf_orden(o: dict, negocio: Negocio, zona: ZoneInfo) -> bytes:
    """Orden de trabajo / comprobante de recepción: lo firma el cliente al dejar el vehículo."""
    e = _estilos()
    salida = io.BytesIO()
    doc = SimpleDocTemplate(salida, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm,
                            bottomMargin=14 * mm, title=f"Orden {o['numero']}", author=negocio.nombre)
    historia = _encabezado(negocio, "ORDEN DE TRABAJO", o["numero"], fecha_local(o["creada"], zona), e)
    historia += [_datos_cliente(o, negocio, e), Spacer(1, 6)]
    datos = _datos_orden(o, negocio)
    datos.append(["Estado actual", NOMBRE_ESTADO[o["estado"]]])
    t = Table(datos, colWidths=[55 * mm, 125 * mm])
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9), ("TEXTCOLOR", (0, 0), (0, -1), GRIS),
                           ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey)]))
    historia += [t]
    historia += [_p("Falla reportada por el cliente", e["sub"]), _p(o["falla"], e["normal"])]
    historia += [_p("Estado al recibirlo (golpes, faltantes, observaciones)", e["sub"]),
                 _p(o["observaciones"] or "Sin observaciones.", e["normal"])]
    if o["diagnostico"]:
        historia += [_p("Diagnóstico", e["sub"]), _p(o["diagnostico"], e["normal"])]
    if o["items"]:
        historia += [_p("Trabajos y repuestos", e["sub"])] + _tabla_items(o, e)
    historia += [_p(f"Fotos de recepción: {len(o['fotos'])}", e["chico"]), Spacer(1, 26)]
    firmas = Table([["______________________________", "______________________________"],
                    ["Firma del cliente", f"Recibió por {negocio.nombre}"]], colWidths=[90 * mm, 90 * mm])
    firmas.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER"), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                                ("TEXTCOLOR", (0, 1), (-1, 1), GRIS)]))
    historia += [firmas, Spacer(1, 10),
                 _p("El cliente declara que los datos son correctos y autoriza el diagnóstico. Ningún trabajo se "
                    "hace sin su aprobación del presupuesto.", e["chico"])]
    doc.build(historia)
    return salida.getvalue()


# ------------------------------------------------------------------ Excel
def _agregar(hoja, fila: list) -> None:
    """Inyección de fórmulas: openpyxl guarda como FÓRMULA todo texto que empieza con '='. Un cliente llamado
    '=HYPERLINK(...)' se ejecutaría al abrir el Excel. Se fuerza el tipo texto (se ve igual, no se ejecuta)."""
    hoja.append(fila)
    for celda in hoja[hoja.max_row]:
        if isinstance(celda.value, str) and celda.value.startswith("="):
            celda.data_type = "s"


def _local(texto: str | None, zona: ZoneInfo):
    return de_texto(texto).astimezone(zona).replace(tzinfo=None) if texto else None


def _valor_excel(campo, valor: str):
    """Los campos numéricos (km) van como número para que Excel los pueda sumar y ordenar."""
    return int(valor) if campo.tipo == "numero" and str(valor).isdigit() else valor


def excel_ordenes(ordenes: list[dict], negocio: Negocio, zona: ZoneInfo) -> bytes:
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Órdenes"
    encabezado = ["Orden", "Ingreso", "Estado", "Cliente", "Teléfono", "Email", negocio.nombre_equipo,
                  *[c.etiqueta for c in negocio.campos_orden], "Falla", "Mano de obra", "Repuestos", "IVA", "Total",
                  "Presupuesto", "Entregada"]
    hoja.append(encabezado)
    for o in ordenes:
        t = o["totales"]
        fila = [o["numero"], _local(o["creada"], zona), NOMBRE_ESTADO[o["estado"]], o["cliente_nombre"],
                telefono_lindo(o["cliente_telefono"]), o["cliente_email"], o["equipo_texto"],
                *[_valor_excel(c, o["datos"].get(c.clave, "")) for c in negocio.campos_orden], o["falla"],
                Decimal(t["mano_obra"]) / 100, Decimal(t["repuestos"]) / 100, Decimal(t["iva"]) / 100,
                Decimal(t["total"]) / 100, NOMBRE_DECISION.get(o["decision"], ""), _local(o["entregada"], zona)]
        _agregar(hoja, fila)
    hoja2 = libro.create_sheet("Ítems")
    hoja2.append(["Orden", "Tipo", "Descripción", "Cantidad", "Precio unitario", "Subtotal"])
    for o in ordenes:
        for it in o["items"]:
            _agregar(hoja2, [o["numero"], NOMBRE_TIPO_ITEM[it["tipo"]], it["descripcion"],
                             Decimal(it["cantidad"]), Decimal(it["precio"]) / 100, Decimal(it["subtotal"]) / 100])
    for h in (hoja, hoja2):
        for celda in h[1]:
            celda.font = Font(bold=True, color="FFFFFF")
            celda.fill = PatternFill("solid", fgColor="1F5FBF")
            celda.alignment = Alignment(vertical="center")
        h.freeze_panes = "A2"
        h.auto_filter.ref = h.dimensions
        for i, col in enumerate(h.iter_cols(min_row=1, max_row=min(h.max_row, 200)), start=1):
            largo = max(len(str(c.value or "")) for c in col)
            h.column_dimensions[get_column_letter(i)].width = min(max(10, largo + 2), 45)
    monedas_hoja1 = [encabezado.index(n) + 1 for n in ("Mano de obra", "Repuestos", "IVA", "Total")]
    for fila in hoja.iter_rows(min_row=2):
        for idx in monedas_hoja1:
            fila[idx - 1].number_format = "#,##0.00"
        fila[1].number_format = "dd/mm/yyyy hh:mm"
        fila[-1].number_format = "dd/mm/yyyy hh:mm"
    for fila in hoja2.iter_rows(min_row=2):
        fila[4].number_format = fila[5].number_format = "#,##0.00"
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()
