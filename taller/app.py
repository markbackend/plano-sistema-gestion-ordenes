"""Servidor web: páginas del taller (con usuario y clave) y la página pública de aprobación del presupuesto.

Arrancar:  .venv/Scripts/python.exe -m uvicorn taller.app:crear_app_por_defecto --factory --port 8000
"""

import hashlib
import hmac
import logging
import secrets
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from .documentos import excel_ordenes, pdf_orden, pdf_presupuesto
from .formato import (ESTADOS, NOMBRE_DECISION, NOMBRE_ESTADO, NOMBRE_TIPO_ITEM, a_texto, cantidad_texto,
                      fecha_local, miles, monto_a_centavos, pesos, telefono_lindo)
from .fotos import ErrorFoto, leer_limitado, procesar_imagen
from .ordenes import IVAS_VALIDOS, Actor, ErrorOrden, NoEncontrado, numero_orden
from .paginas import aviso, boton_post, campo_csrf, e, etiqueta_estado, pagina
from .seguridad import ROLES, DemasiadosIntentos, Sesion, iguales
from .servicios import Servicios, armar

log = logging.getLogger("taller.app")
COOKIE = "sesion"
MAX_FOTOS_POR_ENVIO = 6


class NecesitaLogin(Exception):
    pass


class SinPermiso(Exception):
    pass


def _ir_seguro(ir: str | None) -> str:
    """Evita redirecciones abiertas: solo rutas propias ('/algo', nunca '//otro.sitio' ni 'http://...')."""
    if ir and ir.startswith("/") and not ir.startswith("//") and "\\" not in ir and len(ir) < 300:
        return ir
    return "/"


# Los mensajes de "listo"/"error" viajan en la URL después de cada redirección. Van firmados para que nadie
# pueda mandar un link al dominio del taller con un texto inventado ("?aviso=Pagá por transferencia a...").
# La clave es por proceso: si el servidor se reinicia entre el POST y el GET, el mensaje simplemente no se muestra.
_CLAVE_AVISOS = secrets.token_bytes(32)


def _firma(mensaje: str, tipo: str) -> str:
    return hmac.new(_CLAVE_AVISOS, f"{tipo}|{mensaje}".encode(), hashlib.sha256).hexdigest()[:24]


def _volver(ruta: str, mensaje: str = "", tipo: str = "ok") -> RedirectResponse:
    if mensaje:
        mensaje = mensaje[:300]
        ruta += ("&" if "?" in ruta else "?") + urlencode({"aviso": mensaje, "tipo": tipo, "f": _firma(mensaje, tipo)})
    return RedirectResponse(ruta, status_code=303)


def _mensaje_de(request: Request) -> tuple[str, str]:
    """(mensaje, tipo) de la URL solo si la firma es nuestra; si no, nada."""
    q = request.query_params
    mensaje, tipo = q.get("aviso", ""), q.get("tipo", "")
    if mensaje and hmac.compare_digest(q.get("f", ""), _firma(mensaje, tipo)):
        return mensaje, tipo
    return "", ""


def _aviso_de(request: Request) -> str:
    return aviso(*_mensaje_de(request))


def crear_app(s: Servicios | None = None) -> FastAPI:
    s = s or armar()
    neg, zona = s.negocio, s.zona
    limite_fotos = s.config.foto_max_mb * 1024 * 1024 * MAX_FOTOS_POR_ENVIO + 1024 * 1024

    app = FastAPI(title=f"Gestión de órdenes - {neg.nombre}", version="1.0.0", docs_url=None, redoc_url=None,
                  openapi_url=None, max_body_size=1_000_000)
    app.state.servicios = s

    # ------------------------------------------------------------------ seguridad general
    @app.middleware("http")
    async def encabezados(request: Request, siguiente):
        request.state.id_pedido = uuid.uuid4().hex[:12]
        respuesta = await siguiente(request)
        h = respuesta.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "no-referrer")  # el link de aprobación lleva el token en la URL
        h.setdefault("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; "
                                                "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        h.setdefault("Cache-Control", "no-store")
        return respuesta

    def _html(titulo: str, cuerpo: str, sesion: Sesion | None = None, activo: str = "", status: int = 200,
              publica: bool = False) -> HTMLResponse:
        return HTMLResponse(pagina(titulo, cuerpo, neg.nombre, sesion, activo, publica), status_code=status)

    @app.exception_handler(NecesitaLogin)
    async def _login(request: Request, _exc):
        return RedirectResponse("/entrar?" + urlencode({"ir": request.url.path}), status_code=303)

    @app.exception_handler(SinPermiso)
    async def _permiso(request: Request, _exc):
        return _html("Sin permiso", "<p>Esta parte es solo para el dueño.</p><p><a href='/'>Volver al tablero</a></p>",
                     status=403)

    @app.exception_handler(NoEncontrado)
    async def _no_encontrado(request: Request, exc: NoEncontrado):
        return _html("No encontrado", f"<p>{e(exc)}.</p><p><a href='/'>Volver al tablero</a></p>", status=404)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        textos = {404: "Esa página no existe.", 405: "Acción no permitida.",
                  413: "El archivo es demasiado grande.", 422: "Datos inválidos."}
        return _html("Algo no salió", f"<p>{e(textos.get(exc.status_code, exc.detail))}</p>"
                     "<p><a href='/'>Volver al tablero</a></p>", status=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _validacion(request: Request, _exc):
        return _html("Algo no salió", "<p>Datos inválidos: revisá lo que escribiste o el enlace.</p>"
                     "<p><a href='/'>Volver al tablero</a></p>", status=422)

    @app.exception_handler(Exception)
    async def _error(request: Request, exc: Exception):
        id_pedido = getattr(request.state, "id_pedido", "-")
        log.exception("Error no controlado en %s %s (pedido %s)", request.method, request.url.path, id_pedido)
        return _html("Error", f"<p>Algo falló de nuestro lado. Probá de nuevo; si sigue pasando, avisá con este "
                     f"código: <code>{e(id_pedido)}</code></p>", status=500)

    # ------------------------------------------------------------------ sesión
    def sesion(request: Request) -> Sesion:
        ses = s.seguridad.sesion(request.cookies.get(COOKIE), s.reloj())
        if not ses:
            raise NecesitaLogin()
        return ses

    def dueno(request: Request) -> Sesion:
        ses = sesion(request)
        if not ses.usuario.es_dueno:
            raise SinPermiso()
        return ses

    def actor(ses: Sesion) -> Actor:
        return Actor(ses.usuario.id, ses.usuario.nombre)

    async def formulario(request: Request, ses: Sesion) -> dict:
        datos = await request.form()
        if not iguales(str(datos.get("csrf", "")), ses.csrf):
            raise ErrorOrden("El formulario venció o vino de otro sitio: recargá la página y probá de nuevo")
        return {k: v for k, v in datos.items()}

    def avisar(tareas: BackgroundTasks, orden_id: int, evento: str, token: str | None = None) -> None:
        """Avisa al cliente en segundo plano (después de guardar). Un error del aviso no deshace el cambio."""
        if not s.notificador.debe_avisar(evento):
            return

        def tarea():
            try:
                s.notificador.avisar(s.taller.orden(orden_id), evento, token)
            except Exception:  # noqa: BLE001
                log.exception("No se pudo avisar la orden %s (%s)", orden_id, evento)
        tareas.add_task(tarea)

    # ------------------------------------------------------------------ salud y login
    @app.get("/salud")
    def salud():
        s.base.uno("SELECT 1")
        return {"estado": "ok", "avisos": s.config.avisos_modo, "zona_horaria": s.config.zona_horaria}

    @app.get("/entrar", response_class=HTMLResponse)
    def entrar_form(request: Request, ir: str = "/"):
        if s.seguridad.sesion(request.cookies.get(COOKIE), s.reloj()):
            return RedirectResponse(_ir_seguro(ir), status_code=303)
        sin_usuarios = "" if s.seguridad.hay_usuarios() else aviso(
            "Todavía no hay usuarios: completá DUENO_USUARIO y DUENO_CLAVE en el .env y reiniciá.", "error")
        cuerpo = (_aviso_de(request) + sin_usuarios +
                  f"<form method='post' action='/entrar'><input type='hidden' name='ir' value='{e(_ir_seguro(ir))}'>"
                  "<label>Usuario <input name='usuario' autocomplete='username' required maxlength='30' autofocus></label>"
                  "<label>Contraseña <input type='password' name='clave' autocomplete='current-password' required "
                  "maxlength='128'></label><div class='acciones'><button class='principal'>Entrar</button></div></form>")
        return _html("Entrar", cuerpo)

    @app.post("/entrar")
    async def entrar(request: Request):
        datos = await request.form()
        ip = request.client.host if request.client else "-"
        ir = _ir_seguro(str(datos.get("ir", "/")))
        try:
            resultado = s.seguridad.entrar(str(datos.get("usuario", "")), str(datos.get("clave", "")), ip, s.reloj())
        except DemasiadosIntentos as ex:
            minutos = max(1, round(ex.segundos / 60))
            r = _html("Entrar", aviso(f"Demasiados intentos fallidos. Probá de nuevo en {minutos} minuto(s).", "error"),
                      status=429)
            r.headers["Retry-After"] = str(ex.segundos)
            return r
        if not resultado:
            return _volver("/entrar?" + urlencode({"ir": ir}), "Usuario o contraseña incorrectos", "error")
        id_sesion, ses = resultado
        s.taller.anotar(s.reloj(), actor(ses), "usuario", ses.usuario.id, "entró al sistema", f"IP {ip}")
        r = RedirectResponse(ir, status_code=303)
        r.set_cookie(COOKIE, id_sesion, max_age=s.config.sesion_horas * 3600, httponly=True, samesite="lax",
                     secure=s.config.cookie_segura, path="/")
        return r

    @app.post("/salir")
    async def salir(request: Request):
        ses = s.seguridad.sesion(request.cookies.get(COOKIE), s.reloj())
        if ses:
            datos = await request.form()
            if not iguales(str(datos.get("csrf", "")), ses.csrf):
                return _volver("/", "No se pudo cerrar la sesión: recargá la página", "error")
        s.seguridad.salir(request.cookies.get(COOKIE))
        r = _volver("/entrar", "Sesión cerrada")
        r.delete_cookie(COOKIE, path="/")
        return r

    # ------------------------------------------------------------------ piezas de página
    def _fila_orden(o: dict) -> str:
        decision = ""
        if o["estado"] == "presupuestado":
            decision = (" <span class='etiqueta error'>rechazado</span>" if o["decision"] == "rechazado"
                        else " <small>esperando respuesta</small>")
        return (f"<tr><td class='primero'><a href='/ordenes/{o['id']}'><b>{e(o['numero'])}</b></a></td>"
                f"<td class='oculto-cel'>{e(fecha_local(o['creada'], zona, False))}</td>"
                f"<td class='ancho'>{e(o['cliente_nombre'])}<br><small>{e(telefono_lindo(o['cliente_telefono']))}</small></td>"
                f"<td class='ancho'>{e(o['equipo_texto'])}</td><td class='ancho'>{etiqueta_estado(o['estado'])}{decision}</td>"
                f"<td class='num segundo'>{e(pesos(o['totales']['total'])) if o['items'] else '-'}</td></tr>")

    def _tabla_ordenes(ordenes: list[dict], vacio: str = "No hay órdenes") -> str:
        if not ordenes:
            return f"<p class='suave'>{e(vacio)}</p>"
        return ("<table class='resp'><thead><tr><th>Orden</th><th>Ingreso</th><th>Cliente</th><th>" + e(neg.nombre_equipo) +
                "</th><th>Estado</th><th class='num'>Total</th></tr></thead><tbody>"
                + "".join(_fila_orden(o) for o in ordenes) + "</tbody></table>")

    def _buscador(q: str = "", accion: str = "/ordenes") -> str:
        ident = neg.campo_identificador.etiqueta.lower() if neg.campo_identificador else "número"
        return (f"<form method='get' action='{accion}' class='acciones'><label style='flex:1'>Buscar"
                f"<input type='search' name='q' value='{e(q)}' maxlength='60' "
                f"placeholder='{e(ident)}, nombre, teléfono o número de orden'></label>"
                "<button>Buscar</button></form>")

    def _campos_html(campos, prefijo: str, valores: dict) -> str:
        partes = []
        for c in campos:
            nombre, valor = f"{prefijo}{c.clave}", valores.get(c.clave, "")
            requerido = " required" if c.obligatorio else ""
            if c.opciones:
                opciones = "<option value=''>-</option>" + "".join(
                    f"<option{' selected' if valor == o else ''}>{e(o)}</option>" for o in c.opciones)
                control = f"<select name='{e(nombre)}'{requerido}>{opciones}</select>"
            else:
                tipo = "inputmode='numeric'" if c.tipo == "numero" else ""
                estilo = " style='text-transform:uppercase'" if c.es_identificador else ""
                control = (f"<input name='{e(nombre)}' value='{e(valor)}' maxlength='120' {tipo}{requerido}{estilo}>")
            partes.append(f"<label>{e(c.etiqueta)}{' *' if c.obligatorio else ''} {control}</label>")
        return "".join(partes)

    def _de_prefijo(datos: dict, prefijo: str) -> dict:
        return {k[len(prefijo):]: v for k, v in datos.items() if k.startswith(prefijo)}

    # ------------------------------------------------------------------ tablero
    @app.get("/", response_class=HTMLResponse)
    def tablero(request: Request):
        ses = sesion(request)
        t = s.taller.tablero(s.reloj())
        tarjetas = "".join(
            f"<a class='tarjeta {cls}' href='/ordenes?estado={est}'><b>{t['conteo'].get(est, 0)}</b>"
            f"<span>{e(NOMBRE_ESTADO[est])}</span></a>"
            for est, cls in (("recibido", ""), ("en_diagnostico", ""), ("presupuestado", "alerta"), ("aprobado", "ok"),
                             ("en_reparacion", ""), ("listo", "ok")))
        resumen = (f"<p class='suave'>{e(t['hoy'].strftime('%d/%m/%Y'))} · {t['abiertas']} órdenes abiertas · "
                   f"{len(t['ingresaron_hoy'])} ingresaron hoy · {t['entregadas_hoy']} entregadas hoy"
                   + (f" · aprobado este mes: <b>{e(pesos(t['aprobado_mes']))}</b> ({t['aprobadas_mes']})"
                      if ses.usuario.es_dueno else "") + "</p>")
        secciones = [
            ("Rechazados: llamar al cliente", t["rechazados"], ""),
            ("Aprobados: para empezar", t["para_empezar"], ""),
            ("Listos para retirar", t["listos"], ""),
            ("Esperando respuesta del cliente", t["esperando"], ""),
            ("Falta diagnóstico o presupuesto", t["sin_presupuesto"], ""),
            ("En reparación", t["en_reparacion"], ""),
        ]
        cuerpo = (_aviso_de(request) +
                  _buscador() + resumen + f"<div class='tarjetas'>{tarjetas}</div>"
                  "<div class='acciones'><a class='boton' href='/ordenes/nueva'>Nueva orden</a></div>")
        for titulo, lista, _ in secciones:
            if lista:
                cuerpo += f"<h2>{e(titulo)} ({len(lista)})</h2>" + _tabla_ordenes(lista)
        if not t["abiertas"]:
            cuerpo += "<p class='suave'>No hay órdenes abiertas.</p>"
        return _html("Tablero del día", cuerpo, ses, "/")

    # ------------------------------------------------------------------ órdenes: lista y exportar
    @app.get("/ordenes", response_class=HTMLResponse)
    def lista_ordenes(request: Request, q: str = "", estado: str = "", antes: int | None = None):
        ses = sesion(request)
        if estado and estado not in ESTADOS and estado != "abiertas":
            estado = ""
        ordenes = s.taller.buscar_ordenes(q, estado, antes, limite=50)
        filtros = "".join(
            f"<a href='/ordenes?{urlencode({'estado': k, 'q': q})}' class='etiqueta {'ok' if k == estado else ''}'>"
            f"{e(v)}</a> " for k, v in [("", "Todas"), ("abiertas", "Abiertas")] + list(NOMBRE_ESTADO.items()))
        cuerpo = _buscador(q) + f"<p>{filtros}</p>" + _tabla_ordenes(ordenes, "No se encontraron órdenes")
        if len(ordenes) == 50:
            cuerpo += (f"<p><a href='/ordenes?{urlencode({'q': q, 'estado': estado, 'antes': ordenes[-1]['id']})}'>"
                       "Ver más antiguas &rarr;</a></p>")
        if ses.usuario.es_dueno:
            hoy = s.reloj().astimezone(zona).date()
            cuerpo += ("<h2>Exportar a Excel</h2><form method='get' action='/exportar.xlsx' class='acciones'>"
                       f"<label>Desde <input type='date' name='desde' value='{hoy.replace(day=1)}'></label>"
                       f"<label>Hasta <input type='date' name='hasta' value='{hoy}'></label>"
                       "<button class='secundario'>Descargar Excel</button></form>")
        return _html("Órdenes", cuerpo, ses, "/ordenes")

    @app.get("/exportar.xlsx")
    def exportar(request: Request, desde: date | None = None, hasta: date | None = None, estado: str = ""):
        ses = dueno(request)
        d = s.taller.rango_dia(desde)[0] if desde and date(2000, 1, 1) <= desde <= date(2100, 1, 1) else None
        h = s.taller.rango_dia(hasta)[1] if hasta and date(2000, 1, 1) <= hasta <= date(2100, 1, 1) else None
        ordenes = s.taller.buscar_ordenes("", estado if estado in ESTADOS else "", limite=5000, desde=d, hasta=h)
        s.taller.anotar(s.reloj(), actor(ses), "exportacion", None, "exportó a Excel", f"{len(ordenes)} órdenes")
        nombre = f"ordenes-{s.reloj().astimezone(zona).date()}.xlsx"
        return Response(excel_ordenes(ordenes, neg, zona),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{nombre}"'})

    # ------------------------------------------------------------------ nueva orden
    def _form_nueva(ses: Sesion, cliente_id: int | None, equipo_id: int | None, valores: dict, mensaje: str = "",
                    status: int = 200) -> HTMLResponse:
        partes = [aviso(mensaje, "error"), "<form method='post' action='/ordenes/nueva'>", campo_csrf(ses.csrf)]
        if cliente_id:
            cl = s.taller.cliente(cliente_id)
            partes.append(f"<input type='hidden' name='cliente_id' value='{cliente_id}'>"
                          f"<p class='dato'><small>Cliente</small><b>{e(cl['nombre'])}</b> · "
                          f"{e(telefono_lindo(cl['telefono']))}</p>")
        else:
            partes.append(
                "<p class='suave'>¿Ya es cliente? <a href='/clientes'>Buscalo</a> y abrí la orden desde su ficha.</p>"
                "<fieldset><legend>Cliente</legend>"
                f"<label>Nombre y apellido * <input name='cl_nombre' value='{e(valores.get('cl_nombre', ''))}' required "
                "maxlength='100' autocomplete='off'></label>"
                f"<label>Teléfono (WhatsApp) <input name='cl_telefono' value='{e(valores.get('cl_telefono', ''))}' "
                "inputmode='tel' maxlength='30' placeholder='351 555-1234'></label>"
                f"<label>Email <input type='email' name='cl_email' value='{e(valores.get('cl_email', ''))}' maxlength='120'></label>"
                f"<label>DNI / CUIT <input name='cl_documento' value='{e(valores.get('cl_documento', ''))}' maxlength='20'></label>"
                "</fieldset>")
        if equipo_id:
            eq = s.taller.equipo(equipo_id)
            partes.append(f"<input type='hidden' name='equipo_id' value='{equipo_id}'>"
                          f"<p class='dato'><small>{e(neg.nombre_equipo)}</small><b>{e(eq['texto'])}</b></p>")
        else:
            partes.append(f"<fieldset><legend>{e(neg.nombre_equipo)}</legend>"
                          + _campos_html(neg.campos_equipo, "eq_", _de_prefijo(valores, "eq_")) + "</fieldset>")
        partes.append(
            "<fieldset><legend>Ingreso</legend>" + _campos_html(neg.campos_orden, "or_", _de_prefijo(valores, "or_")) +
            f"<label>Falla que reporta el cliente * <textarea name='falla' required maxlength='2000'>"
            f"{e(valores.get('falla', ''))}</textarea></label>"
            f"<label>Estado al recibirlo (golpes, faltantes, objetos) <textarea name='observaciones' maxlength='2000'>"
            f"{e(valores.get('observaciones', ''))}</textarea></label></fieldset>"
            "<div class='acciones'><button class='principal'>Abrir orden</button></div></form>"
            "<p class='suave'>Las fotos de recepción se suben en la orden, después de abrirla.</p>")
        return _html("Nueva orden", "".join(partes), ses, "/ordenes/nueva", status)

    @app.get("/ordenes/nueva", response_class=HTMLResponse)
    def nueva_orden_form(request: Request, cliente_id: int | None = None, equipo_id: int | None = None):
        ses = sesion(request)
        if equipo_id:
            cliente_id = s.taller.equipo(equipo_id)["cliente_id"]
        return _form_nueva(ses, cliente_id, equipo_id, {})

    @app.post("/ordenes/nueva")
    async def nueva_orden(request: Request):
        ses = sesion(request)
        try:
            datos = await formulario(request, ses)
        except ErrorOrden as ex:
            return _volver("/ordenes/nueva", str(ex), "error")
        cliente_id = int(datos["cliente_id"]) if str(datos.get("cliente_id", "")).isdigit() else None
        equipo_id = int(datos["equipo_id"]) if str(datos.get("equipo_id", "")).isdigit() else None
        ahora, quien = s.reloj(), actor(ses)
        try:
            if equipo_id:
                eq = s.taller.equipo(equipo_id)
                cliente_id = eq["cliente_id"]
                orden_id = s.taller.crear_orden(equipo_id, datos.get("falla", ""), datos.get("observaciones", ""),
                                                _de_prefijo(datos, "or_"), quien, ahora)
            else:
                cliente = _de_prefijo(datos, "cl_")
                orden_id = s.taller.ingreso_rapido(cliente, _de_prefijo(datos, "eq_"), datos.get("falla", ""),
                                                   datos.get("observaciones", ""), _de_prefijo(datos, "or_"), quien,
                                                   ahora, cliente_id)
        except ErrorOrden as ex:
            return _form_nueva(ses, cliente_id, equipo_id, datos, str(ex), 422)
        return _volver(f"/ordenes/{orden_id}", "Orden abierta. Podés subir las fotos de recepción.")

    # ------------------------------------------------------------------ detalle de la orden
    def _botones_estado(o: dict, csrf: str) -> str:
        base, b = f"/ordenes/{o['id']}", []
        est, dec = o["estado"], o["decision"]

        def estado(nuevo: str, texto: str, clase: str = "") -> str:
            return boton_post(f"{base}/estado", texto, csrf, clase, f"<input type='hidden' name='nuevo' value='{nuevo}'>")
        if est == "recibido":
            b.append(estado("en_diagnostico", "Empezar diagnóstico", "principal"))
        elif est == "en_diagnostico":
            if o["items"]:
                b.append(boton_post(f"{base}/enviar-presupuesto", "Enviar presupuesto al cliente", csrf, "principal"))
            else:
                b.append("<span class='suave'>Cargá el presupuesto abajo para poder enviarlo.</span>")
        elif est == "presupuestado":
            if dec == "pendiente":
                b.append(boton_post(f"{base}/aprobar", "Aprobó por teléfono", csrf, "principal"))
                b.append(boton_post(f"{base}/enviar-presupuesto", "Generar link nuevo", csrf, "secundario"))
            else:
                b.append(estado("listo", "Devolver sin reparar", "secundario"))
            b.append(estado("en_diagnostico", "Rehacer presupuesto", "secundario"))
        elif est == "aprobado":
            b.append(estado("en_reparacion", "Empezar reparación", "principal"))
            b.append(estado("en_diagnostico", "Rehacer presupuesto", "secundario"))
        elif est == "en_reparacion":
            b.append(estado("listo", "Marcar listo para retirar", "principal"))
            b.append(estado("en_diagnostico", "Apareció otro problema: rehacer presupuesto", "secundario"))
        elif est == "listo":
            b.append(estado("entregado", "Entregar al cliente", "principal"))
        return "<div class='acciones'>" + "".join(b) + "</div>"

    def _presupuesto_html(o: dict, csrf: str) -> str:
        t = o["totales"]
        filas = []
        for it in o["items"]:
            quitar = (boton_post(f"/ordenes/{o['id']}/items/{it['id']}/quitar", "Quitar", csrf)
                      if o["editable"] else "")
            # En el celular el tipo va junto a la cantidad ("Repuesto · 1 x $ ..."), siempre en la segunda línea.
            filas.append(f"<tr><td class='chico oculto-cel'>{e(NOMBRE_TIPO_ITEM[it['tipo']])}</td>"
                         f"<td class='primero'>{e(it['descripcion'])}</td>"
                         f"<td class='num chico'><span class='solo-cel'>{e(NOMBRE_TIPO_ITEM[it['tipo']])} · </span>"
                         f"{e(cantidad_texto(it['cantidad']))} <span class='solo-cel'>x</span></td>"
                         f"<td class='num chico'>{e(pesos(it['precio']))}</td>"
                         f"<td class='num segundo'>{e(pesos(it['subtotal']))}</td><td class='al-final'>{quitar}</td></tr>")
        if not filas:
            filas.append("<tr><td colspan='6' class='suave primero'>Todavía no hay ítems.</td></tr>")

        def fila_total(texto: str, monto: int, clase: str = "") -> str:
            return (f"<tr class='{clase}'><td colspan='4' class='primero'>{e(texto)}</td>"
                    f"<td class='num segundo'>{e(pesos(monto))}</td><td></td></tr>")
        resumen = fila_total("Mano de obra", t["mano_obra"]) + fila_total("Repuestos", t["repuestos"])
        if t["iva_porcentaje"]:
            resumen += (fila_total("Subtotal sin IVA", t["neto"])
                        + fila_total(f"IVA {cantidad_texto(t['iva_porcentaje'])} %", t["iva"]))
        resumen += fila_total("Total", t["total"], "total")
        html_ = ("<table class='resp'><thead><tr><th>Tipo</th><th>Descripción</th><th class='num'>Cant.</th>"
                 "<th class='num'>Precio unit.</th><th class='num'>Subtotal</th><th></th></tr></thead><tbody>"
                 + "".join(filas) + resumen + "</tbody></table>")
        if o["editable"]:
            opciones_iva = "".join(
                f"<option value='{v}'{' selected' if Decimal(o['iva']) == v else ''}>"
                f"{'Sin IVA' if not v else cantidad_texto(v) + ' %'}</option>" for v in IVAS_VALIDOS)
            html_ += (f"<form method='post' action='/ordenes/{o['id']}/items'>{campo_csrf(csrf)}"
                      "<label>Tipo <select name='tipo'><option value='mano_obra'>Mano de obra</option>"
                      "<option value='repuesto'>Repuesto</option></select></label>"
                      "<label>Descripción <input name='descripcion' required maxlength='200'></label>"
                      "<label>Cantidad <input name='cantidad' value='1' required inputmode='decimal' maxlength='9'></label>"
                      "<label>Precio unitario ($) <input name='precio' required inputmode='decimal' maxlength='20' "
                      "placeholder='15.000'></label><div class='acciones'><button>Agregar ítem</button></div></form>"
                      f"<form method='post' action='/ordenes/{o['id']}/iva' class='acciones'>{campo_csrf(csrf)}"
                      f"<label>IVA <select name='iva'>{opciones_iva}</select></label>"
                      "<button class='secundario'>Cambiar IVA</button></form>")
        else:
            html_ += "<p class='suave'>El presupuesto ya se envió. Para cambiarlo: «Rehacer presupuesto».</p>"
        return html_

    @app.get("/ordenes/{orden_id}", response_class=HTMLResponse)
    def ver_orden(request: Request, orden_id: int):
        ses = sesion(request)
        o = s.taller.orden(orden_id)
        cl, csrf = o["cliente"], ses.csrf
        decision = ""
        if o["decision"] == "pendiente":
            vence = fecha_local(o["token_vence"], zona, False)
            decision = f"<span class='etiqueta alerta'>Esperando respuesta del cliente</span> <small>link hasta el {e(vence)}</small>"
        elif o["decision"] in ("aprobado", "rechazado"):
            color = "ok" if o["decision"] == "aprobado" else "error"
            decision = (f"<span class='etiqueta {color}'>Presupuesto {e(NOMBRE_DECISION[o['decision']].lower())}</span> "
                        f"<small>{e(fecha_local(o['decision_fecha'], zona))}"
                        f"{' · ' + e(o['decision_comentario']) if o['decision_comentario'] else ''}</small>")
        def valor(c) -> str:
            v = o["datos"].get(c.clave) or "-"
            return miles(v) if c.tipo == "numero" and v != "-" else v
        extras = "".join(f"<p class='dato'><small>{e(c.etiqueta)}</small>{e(valor(c))}</p>" for c in neg.campos_orden)
        datos = (f"<div class='columnas'><div>"
                 f"<p class='dato'><small>Cliente</small><a href='/clientes/{cl['id']}'><b>{e(cl['nombre'])}</b></a><br>"
                 f"{e(telefono_lindo(cl['telefono']))} {e(cl['email'])}</p>"
                 f"<p class='dato'><small>{e(neg.nombre_equipo)}</small>{e(o['equipo_texto'])}</p>"
                 f"<p class='dato'><small>Ingreso</small>{e(fecha_local(o['creada'], zona))}</p>{extras}</div><div>"
                 f"<p class='dato'><small>Falla reportada</small>{e(o['falla'])}</p>"
                 f"<p class='dato'><small>Estado al recibirlo</small>{e(o['observaciones'] or '-')}</p>"
                 f"<p class='dato'><small>Diagnóstico</small>{e(o['diagnostico'] or '-')}</p></div></div>")
        editar = (f"<details><summary>Editar datos y diagnóstico</summary>"
                  f"<form method='post' action='/ordenes/{orden_id}/editar'>{campo_csrf(csrf)}"
                  + _campos_html(neg.campos_orden, "or_", o["datos"]) +
                  f"<label>Falla reportada <textarea name='falla' required maxlength='2000'>{e(o['falla'])}</textarea></label>"
                  f"<label>Estado al recibirlo <textarea name='observaciones' maxlength='2000'>{e(o['observaciones'])}</textarea></label>"
                  f"<label>Diagnóstico <textarea name='diagnostico' maxlength='4000'>{e(o['diagnostico'])}</textarea></label>"
                  "<div class='acciones'><button>Guardar</button></div></form></details>")
        fotos = "".join(
            f"<figure><a href='/fotos/{f['id']}'><img src='/fotos/{f['id']}' alt='Foto {i}' loading='lazy'></a>"
            f"<figcaption>{e(fecha_local(f['subida'], zona, False))}"
            + (boton_post(f"/ordenes/{orden_id}/fotos/{f['id']}/borrar", "Borrar", csrf) if ses.usuario.es_dueno else "")
            + "</figcaption></figure>"
            for i, f in enumerate(o["fotos"], 1))
        subir = (f"<form method='post' action='/ordenes/{orden_id}/fotos' enctype='multipart/form-data'>{campo_csrf(csrf)}"
                 f"<label>Agregar fotos (hasta {MAX_FOTOS_POR_ENVIO} por vez, {s.config.foto_max_mb} MB cada una)"
                 "<input type='file' name='fotos' accept='image/jpeg,image/png,image/webp' multiple required></label>"
                 "<div class='acciones'><button class='secundario'>Subir fotos</button></div></form>")
        nombres_aviso = {"enviado": ("Enviado", "ok"), "simulado": ("Simulado (no se envió)", ""),
                         "error": ("Falló", "error"), "sin_destino": ("No se avisó", "alerta"),
                         "enviando": ("Sin confirmar", "alerta")}
        avisos_html = "".join(
            f"<li><span class='etiqueta {nombres_aviso[a['estado']][1]}'>{e(nombres_aviso[a['estado']][0])}</span> "
            f"<small>{e(fecha_local(a['fecha'], zona))} · {e(a['canal'] if a['canal'] != '-' else '')} "
            f"{e(telefono_lindo(a['destino']) if a['canal'] == 'whatsapp' else a['destino'] if a['canal'] != '-' else '')}"
            f"</small><br>{e(a['texto'])}{'<br><small>' + e(a['detalle']) + '</small>' if a['detalle'] else ''}</li>"
            for a in o["avisos"]) or "<li class='suave'>Todavía no se le avisó nada.</li>"
        historial = "".join(
            f"<li><small>{e(fecha_local(h['fecha'], zona))} · <b>{e(h['actor'])}</b></small><br>"
            f"{e(h['accion'])}{': ' + e(h['detalle']) if h['detalle'] else ''}</li>" for h in o["historial"])
        cuerpo = (_aviso_de(request)
                  + f"<p>{etiqueta_estado(o['estado'])} {decision}</p>" + _botones_estado(o, csrf)
                  + f"<p><a href='/ordenes/{orden_id}/orden.pdf'>PDF de la orden</a> · "
                    f"<a href='/ordenes/{orden_id}/presupuesto.pdf'>PDF del presupuesto</a></p>"
                  + datos + editar
                  + "<h2>Presupuesto</h2>" + _presupuesto_html(o, csrf)
                  + f"<h2>Fotos de recepción ({len(o['fotos'])})</h2><div class='fotos'>{fotos}</div>" + subir
                  + f"<h2>Avisos al cliente</h2><ul class='historial'>{avisos_html}</ul>"
                  + f"<h2>Historial</h2><ul class='historial'>{historial}</ul>")
        return _html(f"Orden {o['numero']}", cuerpo, ses, "/ordenes")

    async def _accion(request: Request, orden_id: int, hacer) -> RedirectResponse:
        """Patrón de todos los botones de la orden: sesión + CSRF + acción + volver con un mensaje."""
        ses = sesion(request)
        ruta = f"/ordenes/{orden_id}"
        try:
            datos = await formulario(request, ses)
            mensaje = hacer(ses, datos)
        except NoEncontrado:
            raise
        except ErrorOrden as ex:
            return _volver(ruta, str(ex), "error")
        return _volver(ruta, mensaje)

    @app.post("/ordenes/{orden_id}/estado")
    async def cambiar_estado(request: Request, orden_id: int, tareas: BackgroundTasks):
        def hacer(ses, datos):
            nuevo = str(datos.get("nuevo", ""))
            s.taller.cambiar_estado(orden_id, nuevo, actor(ses), s.reloj(), str(datos.get("nota", "")))
            avisar(tareas, orden_id, nuevo)
            return f"Estado cambiado a: {NOMBRE_ESTADO.get(nuevo, nuevo)}" + (
                ". Se le avisa al cliente." if s.notificador.debe_avisar(nuevo) else ".")
        return await _accion(request, orden_id, hacer)

    @app.post("/ordenes/{orden_id}/enviar-presupuesto")
    async def enviar_presupuesto(request: Request, orden_id: int, tareas: BackgroundTasks):
        def hacer(ses, datos):
            token = s.taller.enviar_presupuesto(orden_id, actor(ses), s.reloj())
            if s.notificador.debe_avisar("presupuestado"):
                avisar(tareas, orden_id, "presupuestado", token)
                return ("Presupuesto enviado: el aviso con el link sale en unos segundos. Recargá la página para "
                        "verlo en «Avisos al cliente».")
            # Si el negocio no avisa automáticamente, solo se registra el texto con el link para mandarlo a mano
            # (sin enviar: en modo real cada WhatsApp se cobra).
            s.notificador.avisar(s.taller.orden(orden_id), "presupuestado", token, enviar=False)
            return "Presupuesto listo: copiá el link de «Avisos al cliente» y mandáselo."
        return await _accion(request, orden_id, hacer)

    @app.post("/ordenes/{orden_id}/aprobar")
    async def aprobar(request: Request, orden_id: int, tareas: BackgroundTasks):
        def hacer(ses, datos):
            s.taller.aprobar_manual(orden_id, actor(ses), s.reloj())
            avisar(tareas, orden_id, "aprobado")
            return "Aprobación registrada."
        return await _accion(request, orden_id, hacer)

    @app.post("/ordenes/{orden_id}/items")
    async def agregar_item(request: Request, orden_id: int):
        def hacer(ses, datos):
            try:
                precio = monto_a_centavos(str(datos.get("precio", "")))
            except ValueError as ex:
                raise ErrorOrden(str(ex)) from None
            s.taller.agregar_item(orden_id, str(datos.get("tipo", "")), str(datos.get("descripcion", "")),
                                  str(datos.get("cantidad", "1")), precio, actor(ses), s.reloj())
            return "Ítem agregado."
        return await _accion(request, orden_id, hacer)

    @app.post("/ordenes/{orden_id}/items/{item_id}/quitar")
    async def quitar_item(request: Request, orden_id: int, item_id: int):
        def hacer(ses, datos):
            s.taller.quitar_item(orden_id, item_id, actor(ses), s.reloj())
            return "Ítem quitado."
        return await _accion(request, orden_id, hacer)

    @app.post("/ordenes/{orden_id}/iva")
    async def cambiar_iva(request: Request, orden_id: int):
        def hacer(ses, datos):
            s.taller.cambiar_iva(orden_id, str(datos.get("iva", "")), actor(ses), s.reloj())
            return "IVA actualizado."
        return await _accion(request, orden_id, hacer)

    @app.post("/ordenes/{orden_id}/editar")
    async def editar_orden(request: Request, orden_id: int):
        def hacer(ses, datos):
            s.taller.editar_orden(orden_id, str(datos.get("falla", "")), str(datos.get("observaciones", "")),
                                  str(datos.get("diagnostico", "")), _de_prefijo(datos, "or_"), actor(ses), s.reloj())
            return "Datos guardados."
        return await _accion(request, orden_id, hacer)

    # ------------------------------------------------------------------ fotos
    @app.post("/ordenes/{orden_id}/fotos", max_body_size=limite_fotos)
    async def subir_fotos(request: Request, orden_id: int):
        ses = sesion(request)
        ruta = f"/ordenes/{orden_id}"
        try:
            datos = await request.form(max_files=MAX_FOTOS_POR_ENVIO, max_fields=10)
        except Exception:  # noqa: BLE001 - multipart inválido o demasiados archivos
            return _volver(ruta, f"No se pudieron leer las fotos (máximo {MAX_FOTOS_POR_ENVIO} por vez)", "error")
        if not iguales(str(datos.get("csrf", "")), ses.csrf):
            return _volver(ruta, "El formulario venció: recargá la página", "error")
        archivos = [a for a in datos.getlist("fotos") if hasattr(a, "read") and getattr(a, "filename", "")]
        if not archivos:
            return _volver(ruta, "Elegí al menos una foto", "error")
        try:
            s.taller.orden(orden_id)  # 404 si no existe, antes de procesar imágenes
            imagenes = [procesar_imagen(await leer_limitado(a, s.fotos.max_bytes), a.filename or "") for a in archivos]
            n = s.fotos.guardar(orden_id, imagenes, actor(ses), s.reloj(), s.taller._anotar)
        except ErrorFoto as ex:
            return _volver(ruta, str(ex), "error")
        finally:
            for a in archivos:
                await a.close()
        return _volver(ruta, f"{n} foto(s) guardada(s).")

    @app.get("/fotos/{foto_id}")
    def ver_foto(request: Request, foto_id: int):
        sesion(request)
        f = s.fotos.foto(foto_id)
        ruta = s.fotos.ruta(f["archivo"])
        if not ruta.is_file():
            raise NoEncontrado("La foto no está en el disco")
        return FileResponse(ruta, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/ordenes/{orden_id}/fotos/{foto_id}/borrar")
    async def borrar_foto(request: Request, orden_id: int, foto_id: int):
        dueno(request)  # las fotos de recepción son la prueba del estado en que llegó: solo el dueño las borra

        def hacer(ses, datos):
            s.fotos.borrar(orden_id, foto_id, actor(ses), s.reloj(), s.taller._anotar)
            return "Foto borrada."
        return await _accion(request, orden_id, hacer)

    # ------------------------------------------------------------------ PDF
    def _pdf(contenido: bytes, nombre: str) -> Response:
        return Response(contenido, media_type="application/pdf",
                        headers={"Content-Disposition": f'inline; filename="{nombre}"'})

    @app.get("/ordenes/{orden_id}/presupuesto.pdf")
    def ver_pdf_presupuesto(request: Request, orden_id: int):
        sesion(request)
        o = s.taller.orden(orden_id)
        return _pdf(pdf_presupuesto(o, neg, zona), f"presupuesto-{o['numero']}.pdf")

    @app.get("/ordenes/{orden_id}/orden.pdf")
    def ver_pdf_orden(request: Request, orden_id: int):
        sesion(request)
        o = s.taller.orden(orden_id)
        return _pdf(pdf_orden(o, neg, zona), f"orden-{o['numero']}.pdf")

    # ------------------------------------------------------------------ clientes
    def _form_cliente(cl: dict, accion: str, csrf: str, boton: str) -> str:
        opciones = "".join(f"<option value='{k}'{' selected' if cl.get('avisos', 'whatsapp') == k else ''}>{v}</option>"
                           for k, v in (("whatsapp", "WhatsApp (o email si no tiene)"), ("email", "Email"),
                                        ("ninguno", "No avisarle")))
        tel = cl.get("telefono", "")
        return (f"<form method='post' action='{accion}'>{campo_csrf(csrf)}"
                f"<label>Nombre y apellido * <input name='nombre' value='{e(cl.get('nombre', ''))}' required maxlength='100'></label>"
                f"<label>Teléfono (WhatsApp) <input name='telefono' value='{e(telefono_lindo(tel) if tel else '')}' "
                "inputmode='tel' maxlength='30'></label>"
                f"<label>Email <input type='email' name='email' value='{e(cl.get('email', ''))}' maxlength='120'></label>"
                f"<label>DNI / CUIT <input name='documento' value='{e(cl.get('documento', ''))}' maxlength='20'></label>"
                f"<label>Avisos <select name='avisos'>{opciones}</select></label>"
                f"<label>Notas <textarea name='notas' maxlength='1000'>{e(cl.get('notas', ''))}</textarea></label>"
                f"<div class='acciones'><button>{e(boton)}</button></div></form>")

    @app.get("/clientes", response_class=HTMLResponse)
    def lista_clientes(request: Request, q: str = ""):
        ses = sesion(request)
        clientes = s.taller.buscar_clientes(q)
        filas = "".join(
            f"<tr><td class='primero'><a href='/clientes/{c['id']}'><b>{e(c['nombre'])}</b></a></td>"
            f"<td class='chico'>{e(telefono_lindo(c['telefono']))}</td>"
            f"<td class='chico'>{e(c['email'])}</td></tr>" for c in clientes)
        tabla = (f"<table class='resp'><thead><tr><th>Nombre</th><th>Teléfono</th><th>Email</th></tr></thead><tbody>{filas}</tbody></table>"
                 if clientes else "<p class='suave'>No se encontraron clientes.</p>")
        cuerpo = (_buscador(q, "/clientes") + tabla +
                  "<details><summary>Cargar un cliente nuevo</summary>" + _form_cliente({}, "/clientes", ses.csrf, "Guardar cliente")
                  + "</details>")
        return _html("Clientes", _aviso_de(request) + cuerpo,
                     ses, "/clientes")

    @app.post("/clientes")
    async def crear_cliente(request: Request):
        ses = sesion(request)
        try:
            datos = await formulario(request, ses)
            cliente_id = s.taller.crear_cliente(datos, actor(ses), s.reloj())
        except ErrorOrden as ex:
            return _volver("/clientes", str(ex), "error")
        return _volver(f"/clientes/{cliente_id}", f"Cliente guardado. Cargá su {neg.nombre_equipo.lower()}.")

    @app.get("/clientes/{cliente_id}", response_class=HTMLResponse)
    def ver_cliente(request: Request, cliente_id: int):
        ses = sesion(request)
        cl = s.taller.cliente(cliente_id)
        equipos = s.taller.equipos_de(cliente_id)
        ordenes = s.taller.buscar_ordenes(limite=50, cliente_id=cliente_id)
        abiertas = {o["equipo_id"] for o in ordenes if o["estado"] != "entregado"}
        lista_eq = "".join(
            f"<li><b>{e(eq['texto'])}</b> "
            + ("<span class='etiqueta alerta'>con orden abierta</span>" if eq["id"] in abiertas else
               f"<a class='boton secundario' href='/ordenes/nueva?equipo_id={eq['id']}'>Nueva orden</a>")
            + f"<details><summary>Editar</summary><form method='post' action='/equipos/{eq['id']}'>{campo_csrf(ses.csrf)}"
            + _campos_html(neg.campos_equipo, "eq_", eq["datos"]) + "<div class='acciones'><button>Guardar</button></div>"
            "</form></details></li>" for eq in equipos) or "<li class='suave'>Sin cargar.</li>"
        cuerpo = (_aviso_de(request)
                  + f"<h2>{e(neg.nombre_equipo)}s</h2><ul class='historial'>{lista_eq}</ul>"
                  + f"<details><summary>Agregar {e(neg.nombre_equipo.lower())}</summary>"
                    f"<form method='post' action='/clientes/{cliente_id}/equipos'>{campo_csrf(ses.csrf)}"
                  + _campos_html(neg.campos_equipo, "eq_", {}) + "<div class='acciones'><button>Agregar</button></div></form></details>"
                  + "<h2>Órdenes</h2>" + _tabla_ordenes(ordenes, "Todavía no tiene órdenes")
                  + "<h2>Datos</h2>" + _form_cliente(cl, f"/clientes/{cliente_id}/editar", ses.csrf, "Guardar cambios"))
        return _html(cl["nombre"], cuerpo, ses, "/clientes")

    @app.post("/clientes/{cliente_id}/editar")
    async def editar_cliente(request: Request, cliente_id: int):
        ses = sesion(request)
        try:
            datos = await formulario(request, ses)
            s.taller.editar_cliente(cliente_id, datos, actor(ses), s.reloj())
        except NoEncontrado:
            raise
        except ErrorOrden as ex:
            return _volver(f"/clientes/{cliente_id}", str(ex), "error")
        return _volver(f"/clientes/{cliente_id}", "Datos guardados.")

    @app.post("/clientes/{cliente_id}/equipos")
    async def crear_equipo(request: Request, cliente_id: int):
        ses = sesion(request)
        try:
            datos = await formulario(request, ses)
            equipo_id = s.taller.crear_equipo(cliente_id, _de_prefijo(datos, "eq_"), actor(ses), s.reloj())
        except NoEncontrado:
            raise
        except ErrorOrden as ex:
            return _volver(f"/clientes/{cliente_id}", str(ex), "error")
        return _volver(f"/ordenes/nueva?equipo_id={equipo_id}", f"{neg.nombre_equipo} cargado. Completá el ingreso.")

    @app.post("/equipos/{equipo_id}")
    async def editar_equipo(request: Request, equipo_id: int):
        ses = sesion(request)
        cliente_id = s.taller.equipo(equipo_id)["cliente_id"]
        try:
            datos = await formulario(request, ses)
            s.taller.editar_equipo(equipo_id, _de_prefijo(datos, "eq_"), actor(ses), s.reloj())
        except ErrorOrden as ex:
            return _volver(f"/clientes/{cliente_id}", str(ex), "error")
        return _volver(f"/clientes/{cliente_id}", "Datos guardados.")

    # ------------------------------------------------------------------ usuarios, cuenta y registro
    @app.get("/usuarios", response_class=HTMLResponse)
    def usuarios(request: Request):
        ses = dueno(request)
        filas = []
        for u in s.seguridad.usuarios():
            activo = "<span class='etiqueta ok'>activo</span>" if u["activo"] else "<span class='etiqueta'>desactivado</span>"
            acciones = ""
            if u["id"] != ses.usuario.id:
                acciones = boton_post(f"/usuarios/{u['id']}/activo", "Desactivar" if u["activo"] else "Activar", ses.csrf,
                                      extra=f"<input type='hidden' name='activo' value='{0 if u['activo'] else 1}'>")
                acciones += (f"<details><summary>Nueva contraseña</summary><form method='post' action='/usuarios/{u['id']}/clave'>"
                             f"{campo_csrf(ses.csrf)}<label>Contraseña <input type='password' name='clave' minlength='8' "
                             "maxlength='128' required autocomplete='new-password'></label><button>Cambiar</button></form></details>")
            filas.append(f"<tr><td class='primero'><b>{e(u['nombre'])}</b><br><small>{e(u['usuario'])}</small></td>"
                         f"<td class='segundo'>{e(ROLES[u['rol']])}</td><td class='chico'>{activo}</td>"
                         f"<td class='ancho'>{acciones}</td></tr>")
        cuerpo = (_aviso_de(request)
                  + "<table class='resp'><thead><tr><th>Nombre</th><th>Rol</th><th>Estado</th><th></th></tr></thead><tbody>"
                  + "".join(filas) + "</tbody></table><h2>Agregar usuario</h2>"
                  f"<form method='post' action='/usuarios'>{campo_csrf(ses.csrf)}"
                  "<label>Nombre <input name='nombre' required maxlength='80'></label>"
                  "<label>Usuario <input name='usuario' required maxlength='30' pattern='[a-zA-Z0-9._-]{3,30}' "
                  "autocomplete='off'></label>"
                  "<label>Contraseña (8 o más) <input type='password' name='clave' minlength='8' maxlength='128' required "
                  "autocomplete='new-password'></label>"
                  "<label>Rol <select name='rol'><option value='empleado'>Empleado</option>"
                  "<option value='dueno'>Dueño</option></select></label>"
                  "<div class='acciones'><button>Crear usuario</button></div></form>"
                  "<p class='suave'>El empleado carga órdenes, presupuestos y fotos. Solo el dueño ve usuarios, "
                  "el registro de cambios, lo facturado y la exportación a Excel.</p>")
        return _html("Usuarios", cuerpo, ses, "/usuarios")

    @app.post("/usuarios")
    async def crear_usuario(request: Request):
        ses = dueno(request)
        try:
            datos = await formulario(request, ses)
            nuevo = s.seguridad.crear_usuario(str(datos.get("usuario", "")), str(datos.get("nombre", "")),
                                              str(datos.get("rol", "")), str(datos.get("clave", "")), s.reloj())
        except (ErrorOrden, ValueError) as ex:
            return _volver("/usuarios", str(ex), "error")
        s.taller.anotar(s.reloj(), actor(ses), "usuario", nuevo, "creó un usuario",
                        f"{datos.get('usuario')} ({ROLES.get(str(datos.get('rol')), '')})")
        return _volver("/usuarios", "Usuario creado.")

    @app.post("/usuarios/{usuario_id}/activo")
    async def activar_usuario(request: Request, usuario_id: int):
        ses = dueno(request)
        try:
            datos = await formulario(request, ses)
            if usuario_id == ses.usuario.id:
                raise ValueError("No te podés desactivar a vos mismo")
            activo = str(datos.get("activo")) == "1"
            s.seguridad.activar(usuario_id, activo)
        except LookupError:
            raise NoEncontrado("No existe ese usuario") from None
        except (ErrorOrden, ValueError) as ex:
            return _volver("/usuarios", str(ex), "error")
        s.taller.anotar(s.reloj(), actor(ses), "usuario", usuario_id, "activó un usuario" if activo else "desactivó un usuario")
        return _volver("/usuarios", "Listo.")

    @app.post("/usuarios/{usuario_id}/clave")
    async def clave_usuario(request: Request, usuario_id: int):
        ses = dueno(request)
        try:
            datos = await formulario(request, ses)
            if not any(u["id"] == usuario_id for u in s.seguridad.usuarios()):
                raise NoEncontrado("No existe ese usuario")
            s.seguridad.cambiar_clave(usuario_id, str(datos.get("clave", "")))
        except NoEncontrado:
            raise
        except (ErrorOrden, ValueError) as ex:
            return _volver("/usuarios", str(ex), "error")
        s.taller.anotar(s.reloj(), actor(ses), "usuario", usuario_id, "cambió la contraseña de un usuario")
        return _volver("/usuarios", "Contraseña cambiada (se cerraron sus sesiones abiertas).")

    @app.get("/cuenta", response_class=HTMLResponse)
    def cuenta(request: Request):
        ses = sesion(request)
        cuerpo = (_aviso_de(request)
                  + f"<p>{e(ses.usuario.nombre)} · usuario <b>{e(ses.usuario.usuario)}</b> · {e(ROLES[ses.usuario.rol])}</p>"
                  f"<h2>Cambiar mi contraseña</h2><form method='post' action='/cuenta/clave'>{campo_csrf(ses.csrf)}"
                  "<label>Contraseña actual <input type='password' name='actual' required autocomplete='current-password'></label>"
                  "<label>Nueva (8 o más) <input type='password' name='nueva' minlength='8' maxlength='128' required "
                  "autocomplete='new-password'></label><div class='acciones'><button>Cambiar</button></div></form>")
        return _html("Mi cuenta", cuerpo, ses)

    @app.post("/cuenta/clave")
    async def cambiar_mi_clave(request: Request):
        ses = sesion(request)
        try:
            datos = await formulario(request, ses)
            ip = request.client.host if request.client else "-"
            if not s.seguridad.verificar(ses.usuario.usuario, str(datos.get("actual", "")), ip, s.reloj()):
                raise ValueError("La contraseña actual no es correcta")
            s.seguridad.cambiar_clave(ses.usuario.id, str(datos.get("nueva", "")))
        except DemasiadosIntentos:
            return _volver("/cuenta", "Demasiados intentos: esperá unos minutos", "error")
        except (ErrorOrden, ValueError) as ex:
            return _volver("/cuenta", str(ex), "error")
        s.taller.anotar(s.reloj(), actor(ses), "usuario", ses.usuario.id, "cambió su contraseña")
        r = _volver("/entrar", "Contraseña cambiada: entrá de nuevo")
        r.delete_cookie(COOKIE, path="/")
        return r

    @app.get("/registro", response_class=HTMLResponse)
    def registro(request: Request, antes: int | None = None):
        ses = dueno(request)
        filas = s.taller.registro(antes, 100)
        def enlace(r: dict) -> str:
            if not r["orden_id"]:
                return ""
            return f"<a href='/ordenes/{int(r['orden_id'])}'>{e(numero_orden(r['orden_id']))}</a> "
        tabla = "".join(
            f"<tr><td class='chico'>{e(fecha_local(r['fecha'], zona))}</td><td class='primero'><b>{e(r['actor'])}</b></td>"
            f"<td class='ancho'>{e(r['accion'])}</td><td class='ancho'>{enlace(r)}{e(r['detalle'])}</td></tr>" for r in filas)
        mas = (f"<p><a href='/registro?antes={filas[-1]['id']}'>Ver anteriores &rarr;</a></p>" if len(filas) == 100 else "")
        cuerpo = ("<p class='suave'>Quién hizo cada cambio, del más nuevo al más viejo.</p>"
                  "<table class='resp'><thead><tr><th>Fecha</th><th>Quién</th><th>Qué</th><th>Detalle</th></tr></thead><tbody>"
                  + tabla + "</tbody></table>" + mas)
        return _html("Registro de cambios", cuerpo, ses, "/registro")

    # ------------------------------------------------------------------ página pública del cliente
    def _pagina_publica(o: dict, token: str, mensaje: str = "", tipo: str = "") -> HTMLResponse:
        t = o["totales"]
        filas = "".join(
            f"<tr><td class='primero'>{e(it['descripcion'])}<br><small>{e(NOMBRE_TIPO_ITEM[it['tipo']])} · "
            f"{e(cantidad_texto(it['cantidad']))} x {e(pesos(it['precio']))}</small></td>"
            f"<td class='num segundo'>{e(pesos(it['subtotal']))}</td></tr>" for it in o["items"])
        if t["iva_porcentaje"]:
            filas += (f"<tr><td class='primero'>IVA {e(cantidad_texto(t['iva_porcentaje']))} %</td>"
                      f"<td class='num segundo'>{e(pesos(t['iva']))}</td></tr>")
        filas += f"<tr class='total'><td class='primero'>Total</td><td class='num segundo'>{e(pesos(t['total']))}</td></tr>"
        estado = ""
        if o["decision"] == "aprobado":
            estado = aviso(f"Aprobaste este presupuesto el {fecha_local(o['decision_fecha'], zona)}. Ya estamos con tu "
                           f"{neg.nombre_equipo.lower()}.", "ok")
        elif o["decision"] == "rechazado":
            estado = aviso(f"Rechazaste este presupuesto el {fecha_local(o['decision_fecha'], zona)}. Te vamos a contactar.",
                           "error")
        elif o["link_vencido"] or o["estado"] != "presupuestado":
            estado = aviso("Este link ya no está activo. Pedile al taller que te mande uno nuevo.", "error")
        botones = ""
        if not estado:
            botones = (f"<form method='post' action='/p/{e(token)}'>"
                       "<label>Comentario (opcional) <textarea name='comentario' maxlength='500'></textarea></label>"
                       "<div class='acciones'><button class='principal' name='decision' value='aprobar'>Aprobar presupuesto</button>"
                       "<button class='secundario' name='decision' value='rechazar'>No, gracias</button></div></form>")
        contacto = " · ".join(x for x in (neg.telefono, neg.direccion) if x)
        if estado and tipo == "ok":
            mensaje = ""  # ya lo dice el recuadro del estado: no repetir dos avisos verdes iguales
        cuerpo = (aviso(mensaje, tipo) + estado
                  + f"<p>Hola {e(o['cliente']['nombre'].split()[0])}, este es el presupuesto para tu "
                    f"<b>{e(o['equipo_texto'])}</b> (orden {e(o['numero'])}).</p>"
                  + (f"<p class='dato'><small>Diagnóstico</small>{e(o['diagnostico'])}</p>" if o["diagnostico"] else "")
                  + f"<table class='resp'><tbody>{filas}</tbody></table>"
                  + f"<p class='suave'>Montos en pesos. Válido hasta el {e(fecha_local(o['token_vence'], zona, False))}.</p>"
                  + botones
                  + f"<p><a href='/p/{e(token)}/presupuesto.pdf'>Descargar el presupuesto en PDF</a></p>"
                  + f"<p class='suave'>{e(neg.nombre)}{' · ' + e(contacto) if contacto else ''}</p>")
        return _html("Presupuesto", cuerpo, publica=True)

    def _link_invalido() -> HTMLResponse:
        return _html("Presupuesto", aviso("Este link no es válido o fue reemplazado por uno nuevo. Pedile al taller "
                                          "que te lo mande de nuevo.", "error"), status=404, publica=True)

    @app.get("/p/{token}", response_class=HTMLResponse)
    def ver_presupuesto_publico(request: Request, token: str):
        o = s.taller.orden_por_token(token, s.reloj())
        if not o:
            return _link_invalido()
        return _pagina_publica(o, token, *_mensaje_de(request))

    @app.get("/p/{token}/presupuesto.pdf")
    def pdf_publico(token: str):
        o = s.taller.orden_por_token(token, s.reloj())
        if not o:
            return _link_invalido()
        return _pdf(pdf_presupuesto(o, neg, zona), f"presupuesto-{o['numero']}.pdf")

    @app.post("/p/{token}")
    async def decidir(request: Request, token: str, tareas: BackgroundTasks):
        o = s.taller.orden_por_token(token, s.reloj())
        if not o:
            return _link_invalido()
        datos = await request.form()
        decision = str(datos.get("decision", ""))
        if decision not in ("aprobar", "rechazar"):
            return _volver(f"/p/{token}", "Elegí aprobar o rechazar", "error")
        try:
            s.taller.decision_cliente(token, decision == "aprobar", str(datos.get("comentario", "")), s.reloj())
        except ErrorOrden as ex:
            return _volver(f"/p/{token}", str(ex), "error")
        if decision == "aprobar":
            avisar(tareas, o["id"], "aprobado")
            return _volver(f"/p/{token}", "¡Gracias! Presupuesto aprobado. Te avisamos cuando esté listo.")
        return _volver(f"/p/{token}", "Listo, registramos tu respuesta. Te vamos a contactar.")

    return app


def crear_app_por_defecto() -> FastAPI:
    """Punto de entrada para uvicorn (--factory)."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        servicios = armar()
    except ValueError as ex:  # incluye ErrorNegocio: mensaje claro en vez de un traceback
        log.error("No se pudo arrancar: %s", ex)
        raise SystemExit(1) from None
    for problema in servicios.config.problemas():
        log.warning("Configuración: %s", problema)
    if not servicios.seguridad.hay_usuarios():
        log.warning("No hay usuarios: completá DUENO_USUARIO y DUENO_CLAVE en el .env")
    return crear_app(servicios)
