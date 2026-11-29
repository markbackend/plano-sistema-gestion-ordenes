"""HTML hecho en el servidor: plantilla común, menú y piezas reutilizables. Sin JavaScript ni archivos externos.

Todo texto que viene de la base o del usuario pasa por e() (escape HTML).
"""

import html

from .estilo import ESTILO_BASE
from .formato import COLOR_ESTADO, NOMBRE_ESTADO

ESTILO_PROPIO = """
.barra{display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px;margin:-8px 0 18px;padding-bottom:10px;
border-bottom:1px solid var(--borde)}
.barra .marca{font-weight:700;color:var(--texto);margin-right:6px}
.barra a{padding:4px 2px;font-weight:500}.barra a.activo{color:var(--texto);border-bottom:2px solid var(--marca)}
.barra .derecha{margin-left:auto;display:flex;gap:10px;align-items:center}
.barra form{margin:0}.barra button{background:#eef2f7;color:var(--texto);padding:5px 10px;font-size:13px}
.tarjetas{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;margin:8px 0 18px}
.tarjeta{border:1px solid var(--borde);border-radius:10px;padding:12px;background:#fbfcfd}
.tarjeta b{display:block;font-size:1.6rem;line-height:1.2}.tarjeta span{color:var(--suave);font-size:13px}
.tarjeta.alerta{border-color:#f0d78a;background:var(--alerta-fondo)}.tarjeta.ok{border-color:#b7dfc3;background:var(--ok-fondo)}
.en-linea{display:inline}
.acciones{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:10px 0}
.acciones form{margin:0}
button.secundario,a.boton.secundario{background:#eef2f7;color:var(--texto)}
button.secundario:hover{background:#dde4ee}
button.peligro{background:var(--error)}
a.boton{display:inline-block;font-weight:600;padding:8px 14px;border-radius:8px;background:var(--marca);color:#fff}
a.boton:hover{text-decoration:none;background:var(--marca-osc)}
.aviso.ok{background:var(--ok-fondo);border-left-color:var(--ok)}.aviso.error{background:var(--error-fondo);border-left-color:var(--error)}
.fotos{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:10px}
.fotos figure{margin:0;border:1px solid var(--borde);border-radius:8px;overflow:hidden;background:#fafbfc}
.fotos img{display:block;width:100%;height:120px;object-fit:cover}
.fotos figcaption{padding:4px 8px;font-size:12px;display:flex;justify-content:space-between;align-items:center}
.fotos figcaption button{padding:2px 8px;font-size:12px;background:#eef2f7;color:var(--texto)}
.columnas{display:grid;grid-template-columns:1fr 1fr;gap:0 28px}
.dato{margin:0 0 6px}.dato small{display:block}
.total td{font-weight:700;font-size:1.05rem}
.num{text-align:right;white-space:nowrap}
.historial li{margin-bottom:6px}
fieldset{border:1px solid var(--borde);border-radius:10px;padding:10px 14px 4px;margin:0 0 14px}
legend{font-weight:600;padding:0 6px}
details summary{cursor:pointer;font-weight:600;margin:6px 0}
.publica{max-width:720px}
input[type=file]{font:inherit;width:100%;padding:10px;border:1px dashed #b8c0ca;border-radius:8px;background:#fafbfc}
.negocio{color:var(--suave);font-weight:600;margin:0 0 4px}
.solo-cel{display:none}
@media (max-width:700px){.columnas{grid-template-columns:1fr}.barra .derecha{margin-left:0}
.acciones button,.acciones a.boton{flex:1 1 auto;text-align:center}}
"""

# Tablas que en el celular se convierten en tarjetas (sin scroll de costado: los montos y el estado siempre se ven).
# Va DESPUÉS del estilo base para ganarle a "table{display:block;overflow-x:auto;white-space:nowrap}".
ESTILO_CELULAR = """
@media (max-width:700px){
 table.resp{display:block;overflow:visible;white-space:normal}
 table.resp thead{display:none}
 table.resp tbody{display:block}
 table.resp tr{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:flex-start;gap:2px 8px;
  padding:10px 2px;border-bottom:1px solid var(--borde)}
 table.resp td{display:block;border:0;padding:0}
 table.resp td.ancho{flex-basis:100%;order:3}
 table.resp td.oculto-cel{display:none}
 table.resp td.primero{order:1;flex:1 1 calc(100% - 140px)}
 table.resp td.segundo{order:2;flex:0 0 auto;text-align:right;margin-left:auto}
 table.resp td.chico{order:3;font-size:13px;color:var(--suave);text-align:left}
 table.resp td.al-final{order:4;margin-left:auto}
 table.resp td:empty{display:none}
 table.resp .solo-cel{display:inline}
}
"""


def e(valor) -> str:
    return html.escape(str(valor if valor is not None else ""), quote=True)


def etiqueta_estado(estado: str) -> str:
    return f"<span class='etiqueta {COLOR_ESTADO.get(estado, '')}'>{e(NOMBRE_ESTADO.get(estado, estado))}</span>"


def campo_csrf(csrf: str) -> str:
    return f"<input type='hidden' name='csrf' value='{e(csrf)}'>"


def boton_post(accion: str, texto: str, csrf: str, clase: str = "", extra: str = "") -> str:
    return (f"<form method='post' action='{e(accion)}' class='en-linea'>{campo_csrf(csrf)}{extra}"
            f"<button class='{e(clase)}'>{e(texto)}</button></form>")


def aviso(texto: str, tipo: str = "") -> str:
    if not texto:
        return ""
    return f"<p class='aviso {e(tipo if tipo in ('ok', 'error') else '')}' role='status'>{e(texto)}</p>"


MENU = [("/", "Tablero", False), ("/ordenes", "Órdenes", False), ("/ordenes/nueva", "Nueva orden", False),
        ("/clientes", "Clientes", False), ("/usuarios", "Usuarios", True), ("/registro", "Registro", True)]


def pagina(titulo: str, cuerpo: str, negocio: str, sesion=None, activo: str = "", publica: bool = False) -> str:
    barra = ""
    if sesion:
        enlaces = "".join(
            f"<a href='{ruta}' class='{'activo' if ruta == activo else ''}'>{e(nombre)}</a>"
            for ruta, nombre, solo_dueno in MENU if not solo_dueno or sesion.usuario.es_dueno)
        barra = (f"<nav class='barra'><span class='marca'>{e(negocio)}</span>{enlaces}"
                 f"<span class='derecha'><a href='/cuenta'>{e(sesion.usuario.nombre)}</a>"
                 f"<form method='post' action='/salir'>{campo_csrf(sesion.csrf)}<button>Salir</button></form>"
                 f"</span></nav>")
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><title>{e(titulo)} - {e(negocio)}</title>
<style>{ESTILO_PROPIO}{ESTILO_BASE}{ESTILO_CELULAR}</style></head>
<body class="{'publica' if publica else ''}">{barra}{f"<p class='negocio'>{e(negocio)}</p>" if publica else ""}<h1>{e(titulo)}</h1>{cuerpo}</body></html>"""
