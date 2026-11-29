# Sistema de gestión con órdenes de trabajo, presupuestos y aviso por WhatsApp

Sistema web para un taller (mecánico, de electrónica, de electrodomésticos o cualquier servicio técnico) que
reemplaza el cuaderno y las planillas: se recibe el vehículo o equipo, se arma el presupuesto, el cliente lo
aprueba desde un link en el celular y le llega un aviso por WhatsApp o email en cada cambio de estado.

Lo usan el dueño y sus empleados desde el navegador, pensado para el **celular en el taller**. Las páginas se
arman en el servidor (HTML y CSS, sin JavaScript ni frameworks de frontend): carga rápido, se instala fácil y no
hay una app aparte que mantener.

Hecho en Python 3.12 + FastAPI + SQLite. Funciona completo sin internet ni cuentas (avisos simulados) para
probarlo y adaptarlo antes de conectar WhatsApp o el mail del cliente.

## Para qué tipo de cliente

Talleres mecánicos y de motos, servicio técnico de celulares, computadoras o electrodomésticos, gomerías,
cerrajerías, empresas de mantenimiento: cualquier negocio que recibe un equipo, lo revisa, presupuesta y lo
devuelve. Pedidos reales de Workana que cubre:

- "Sistema web para taller mecánico: órdenes de trabajo, clientes, vehículos y presupuestos"
- "Plataforma para servicio técnico con estado de la reparación y aviso al cliente"
- "Gestión de órdenes con PDF del presupuesto y reportes en Excel"

Para gestión médica o de transporte sirve la base (usuarios, roles, fichas, estados, historial, avisos), pero hay
que cambiar bastante el modelo de datos: ver "CÓMO ADAPTARLO A UN CLIENTE".

## Qué hace

- **Usuarios con roles**: dueño (todo) y empleado (órdenes, clientes, fotos y presupuestos; no ve usuarios,
  registro, la facturación del mes ni el Excel, y no borra fotos de recepción). Contraseñas con scrypt, sesiones del lado del servidor, CSRF en todos los
  formularios, límite de intentos de login y cierre de sesión al desactivar un usuario o cambiar la clave.
- **Clientes y sus vehículos o equipos** con **campos configurables** en `negocio.json` (patente, marca, modelo,
  año... o número de serie, IMEI, etc.). El teléfono se guarda en formato WhatsApp (`549...`) y no se permite
  cargar dos veces el mismo cliente (mismo teléfono o email).
- **Órdenes de trabajo** con estados: recibido, en diagnóstico, presupuestado, aprobado, en reparación, listo para
  retirar, entregado. Solo se permiten los pasos que tienen sentido (no se pasa de "recibido" a "entregado").
  Campos de la orden configurables (km, nivel de combustible, accesorios...).
- **Fotos de recepción** (rayones, golpes): tipo real por los primeros bytes (JPG, PNG, WEBP), tamaño máximo por
  foto, cantidad máxima por orden, se vuelven a guardar con Pillow (se borra el EXIF con la ubicación GPS del
  celular y se achican a 1600 px), nombre aleatorio en disco y solo se ven con sesión.
- **Presupuesto con ítems** de mano de obra y repuestos, cantidades con decimales (1,5 h), montos en pesos
  guardados en centavos (sin errores de redondeo), IVA opcional (0 %, 10,5 %, 21 %, 27 %) y subtotales.
- **Aprobación del cliente con un link único**, sin cuenta: ve el detalle desde el celular y toca "Aprobar" o
  "No, gracias", con comentario. El link vence cuando vence el presupuesto (nunca después de la validez que dice
  el PDF), sirve para una sola decisión y para buscar la orden solo se guarda su hash. El link completo queda
  únicamente en el texto del aviso de la orden, para poder reenviarlo a mano. Si el cliente aprueba por teléfono,
  el dueño lo marca con un botón.
- **Avisos por WhatsApp o email en cada cambio de estado** (se elige en `negocio.json` qué estados avisan y en la
  ficha del cliente por dónde). En modo simulado no se envía nada: se guarda lo que se habría mandado y se ve en
  la orden. En modo real usa plantillas de la API oficial de WhatsApp (Cloud API de Meta) o SMTP.
- **PDF del presupuesto y de la orden** (con los datos del negocio, ítems, totales y firma de conformidad).
- **Historial de cada orden** y **registro general** de quién hizo cada cambio (con el antes y el después).
- **Búsqueda** por patente, nombre (sin importar acentos ni mayúsculas) o teléfono (como lo escriba: con o sin 0,
  15 o +54 9).
- **Tablero del día**: cuántas órdenes hay en cada estado, rechazados para llamar, aprobados para empezar, listos
  para retirar, esperando respuesta y (para el dueño) lo aprobado en el mes.
- **Exportar a Excel** las órdenes (dueño, con filtro de fechas), protegido contra inyección de fórmulas.
- **Datos de ejemplo** para mostrarle el sistema al cliente con un taller ya cargado.

## Probarlo en 1 minuto (sin cuentas ni claves)

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt      # Linux/Mac: .venv/bin/python
.venv/Scripts/python.exe demo.py
```

La demo recorre el flujo completo contra el servidor de verdad (en memoria, con base temporal): login, alta de
orden con fotos, diagnóstico y presupuesto, envío del link, el cliente aprueba desde el link, reparación, listo,
entregado, avisos simulados de cada paso, historial, PDF, búsqueda, tablero, Excel y los permisos del empleado.
Tarda menos de 2 segundos y deja los PDF y el Excel en `salidas/demo/`.

Para verlo en el navegador con datos de ejemplo:

```bash
.venv/Scripts/python.exe -m taller.datos_demo        # 8 órdenes de ejemplo en datos/taller.db
.venv/Scripts/python.exe -m uvicorn taller.app:crear_app_por_defecto --factory --port 8000
```

Entrar en http://127.0.0.1:8000 con `dueno` / `dueno1234` o `empleado` / `empleado1234` (solo para la demo).

## Instalar y configurar

1. `python -m venv .venv` y `.venv/Scripts/python.exe -m pip install -r requirements.txt` (Python 3.12).
2. Copiar `.env.example` a `.env` y completarlo (cada variable está explicada ahí). Lo mínimo:
   `URL_PUBLICA`, `DUENO_USUARIO` y `DUENO_CLAVE` (el primer dueño se crea solo al arrancar con la base vacía;
   después cambiar la clave desde "Mi cuenta").
3. Editar `negocio.json`: nombre, dirección, teléfono y CUIT del negocio (salen en el PDF), cómo se llama el equipo
   ("Vehículo", "Equipo", "Moto"), sus campos, los campos de la orden, IVA por defecto, validez del presupuesto y
   en qué estados se avisa al cliente. Si algo está mal, el servidor no arranca y dice qué.
4. Levantar el servidor:

```bash
.venv/Scripts/python.exe -m uvicorn taller.app:crear_app_por_defecto --factory --port 8000
```

### Avisos reales por WhatsApp (Cloud API de Meta)

1. En [developers.facebook.com](https://developers.facebook.com): app de tipo Business con WhatsApp, copiar el
   **Phone Number ID** y generar un **token permanente** (usuario del sistema del Business Manager con permiso
   `whatsapp_business_messaging`).
2. Crear dos plantillas en el WhatsApp Manager, categoría **Utility**, idioma `es_AR`:
   - `estado_orden`: "Hola {{1}}, tu {{2}}, orden {{3}}, ahora está: {{4}}. Cualquier consulta respondé este
     mensaje."
   - `presupuesto_orden`: "Hola {{1}}, ya está el presupuesto de la orden {{2}}: {{3}} pesos. Podés verlo y
     aprobarlo con el botón." con un botón de tipo URL "Ver presupuesto" a `https://<dominio>/p/{{1}}`.
3. En el `.env`: `AVISOS_MODO=real`, `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID` y los nombres de las plantillas
   si se cambiaron.

El taller casi siempre escribe cuando pasaron más de 24 h desde el último mensaje del cliente, así que WhatsApp
solo deja mandar plantillas aprobadas. Cada plantilla entregada la cobra Meta al negocio: por eso se elige qué
estados avisan. Detalle de reglas, límites y fuentes en `APRENDIZAJE.md`.

### Avisos por email

`SMTP_HOST`, `SMTP_PUERTO`, `SMTP_USUARIO`, `SMTP_CLAVE`, `SMTP_REMITENTE` y `SMTP_SEGURIDAD` (`starttls` en 587 o
`ssl` en 465). Con Gmail hace falta una "contraseña de aplicación". Se usa cuando el cliente eligió email o no
tiene teléfono.

Si un aviso falla, la orden igual cambia de estado: el error queda guardado y se ve en la orden.

## Rutas

| Ruta | Para qué |
|---|---|
| `GET /` | tablero del día |
| `GET /ordenes`, `GET/POST /ordenes/nueva`, `GET /ordenes/{id}` | lista con búsqueda y filtro, alta y ficha |
| `POST /ordenes/{id}/estado`, `/enviar-presupuesto`, `/aprobar`, `/items`, `/iva`, `/editar`, `/fotos` | acciones sobre la orden |
| `GET /ordenes/{id}/presupuesto.pdf`, `/orden.pdf` | PDF |
| `GET /exportar.xlsx?desde=&hasta=` | Excel de órdenes |
| `GET /clientes`, `/clientes/{id}` | clientes, sus equipos y sus órdenes |
| `GET /usuarios`, `GET /registro` | usuarios y registro de cambios (solo dueño) |
| `GET /cuenta` | cambiar mi contraseña |
| `GET/POST /p/{token}` | página pública del presupuesto para el cliente (sin cuenta) |
| `GET /p/{token}/presupuesto.pdf` | PDF desde el link público |
| `GET /salud` | chequeo de vida |

No tiene `/docs`: es un sistema de páginas, no una API pública.

## Pruebas

```bash
.venv/Scripts/python.exe -m pytest
```

**121 pruebas**, sin internet ni claves (base temporal, reloj inyectado, WhatsApp con `httpx.MockTransport` y
SMTP falso). Cubren: totales con y sin IVA, montos en formato argentino y ambiguos, cantidades con coma; cada
cambio de estado permitido y prohibido; aprobar y rehacer el presupuesto a la vez sin romper el estado; link
vencido, usado o inventado; clientes duplicados; fotos (tipo falso, archivo disfrazado, demasiado grande,
demasiadas, EXIF con GPS borrado, foto de otra orden); login, límite de intentos, redirección abierta, sesión
vencida y usuario desactivado; CSRF y roles en cada formulario; escape de HTML; mensajes inventados en la URL;
PDF y Excel (inyección de fórmulas); avisos por WhatsApp y email con su formato exacto, errores y reintentos;
zona horaria en el tablero del día; link que vence con el presupuesto, presupuesto que no se manda solo si no está
en `avisar_en`, búsqueda de teléfonos con 0 y 15, antes y después al editar, montos absurdos.

## Desplegar

Necesita **HTTPS** (el link de aprobación lleva un token) y **una sola instancia** (SQLite).

- **Render / Railway**: comando del `Procfile`, variables del `.env` en el panel, `COOKIE_SEGURA=1`, `URL_PUBLICA`
  con el dominio `https://...` y un **disco persistente** montado en `datos/` (base y fotos; si no, se borran en
  cada despliegue). El `Procfile` confía en los encabezados del proxy (`--forwarded-allow-ips=*`) para ver la IP
  real de cada usuario en el límite de intentos: no exponer uvicorn directo a internet con esa opción.
- **VPS (Ubuntu)**: clonar, crear el venv, `uvicorn` detrás de Caddy o nginx (HTTPS) con un servicio de systemd.
- **Backup diario** de la base y las fotos fuera del servidor:
  `sqlite3 datos/taller.db ".backup copia.db"` y copiar `datos/fotos/`.

## Estructura

```
taller/
  config.py        variables de entorno (.env)
  negocio.py       carga y valida negocio.json (datos del taller, campos, estados que avisan)
  formato.py       estados, pesos y centavos, fechas en hora argentina, teléfonos, búsqueda sin acentos
  base.py          SQLite: tablas, transacciones
  seguridad.py     usuarios, scrypt, sesiones, CSRF, límite de intentos
  ordenes.py       reglas: clientes, equipos, órdenes, estados, ítems, totales, link, tablero, registro
  fotos.py         subida segura de fotos
  avisos.py        WhatsApp (Cloud API) y email, con versiones falsas
  documentos.py    PDF (reportlab) y Excel (openpyxl)
  paginas.py       armado del HTML y estilo base      estilo.py  CSS
  servicios.py     arma todas las piezas               app.py     servidor FastAPI y páginas
  datos_demo.py    datos de ejemplo
negocio.json       datos del negocio (lo que edita el cliente)
demo.py            demo de punta a punta      tests/   121 pruebas
APRENDIZAJE.md     lo investigado (Meta, seguridad, PDF, Excel), fuentes, límites y trampas
```

## CÓMO ADAPTARLO A UN CLIENTE

| # | Qué cambiar | Archivo | Tiempo |
|---|---|---|---|
| 1 | Datos del negocio, nombre del equipo, campos del equipo y de la orden, IVA, validez, estados que avisan | `negocio.json` | 30-60 min |
| 2 | Cargar los datos de ejemplo, recorrerlo con el cliente en una videollamada y anotar qué falta | `taller/datos_demo.py` | 30-60 min |
| 3 | Si los estados son otros (ej. "esperando repuesto"): agregarlos en `ESTADOS` y en los pasos permitidos | `taller/formato.py`, `taller/ordenes.py` | 1-2 h |
| 4 | Textos de los avisos, tono (vos/usted) y pie del PDF; logo en el PDF si lo pide | `taller/avisos.py`, `taller/documentos.py` | 30-60 min |
| 5 | Colores del negocio (variables al principio del CSS) | `taller/estilo.py` | 15 min |
| 6 | Plantillas de WhatsApp con el nombre del negocio, mandarlas a aprobar desde la cuenta del cliente; o SMTP | WhatsApp Manager / `.env` | 30 min + espera |
| 7 | Desplegar con HTTPS y disco persistente, crear los usuarios reales, hacer una orden completa de prueba | Render/VPS | 1-2 h |
| 8 | Extras que se cobran aparte: stock de repuestos, cobros y caja (`plano-mercadopago-pagos`), facturación AFIP (`plano-facturas-pdf` sirve de base), turnos (`plano-turnos-whatsapp`), recordatorio de service por km o fecha, varias sucursales, PostgreSQL | módulo nuevo | 3-15 h c/u |

Total típico: **6-12 horas** sin extras.

Para otros rubros:

- **Servicio técnico**: en `negocio.json` el equipo pasa a ser "Equipo" con campos tipo, marca, modelo, número de
  serie (identificador) y accesorios entregados; los km y el combustible se reemplazan por "contraseña de
  desbloqueo" o lo que pida.
- **Transporte o flota**: el equipo es el vehículo de la empresa y la orden es el mantenimiento; agregar el chofer o
  la unidad como campo.
- **Gestión médica**: no conviene forzarlo. Sirven usuarios, roles, sesiones, registro de cambios, búsqueda, PDF y
  avisos, pero los datos de salud tienen reglas propias (Ley 26.529 de historia clínica y 25.326 de datos
  personales): presupuestarlo como desarrollo nuevo sobre esta base.

## Qué preguntarle al cliente

1. ¿Cuántas personas lo van a usar y quién puede hacer qué? ¿Los empleados pueden ver los precios y aprobar?
2. ¿Qué datos anotás hoy del vehículo/equipo y de la recepción (km, combustible, accesorios, rayones)?
3. ¿Qué estados usás? ¿Hay pasos que no están (esperando repuesto, en garantía, en otro taller)?
4. ¿Presupuestás con IVA o sin IVA? ¿Separás mano de obra y repuestos? ¿Cuántos días vale el presupuesto?
5. ¿Avisamos por WhatsApp o por mail? ¿En qué cambios? Cada aviso por WhatsApp tiene un costo de Meta por mensaje
   (lo paga el negocio, aparte de mi trabajo). ¿El número del taller ya usa WhatsApp Business API?
6. ¿Qué tiene que tener el PDF (logo, CUIT, condiciones, firma)? ¿Necesitás factura electrónica o alcanza con el
   presupuesto?
7. ¿Tenés datos en un Excel para pasar al sistema (clientes, vehículos)?
8. ¿Dónde lo alojamos: tenés servidor o lo dejo en Render/Railway a tu nombre? ¿Tenés dominio?

## Qué no se probó

- **No se probó contra la API real de Meta ni con un servidor SMTP real** (no hay cuenta en este plano): los avisos
  van a un WhatsApp y un email falsos, y las pruebas verifican el JSON exacto contra la documentación oficial (ver
  `APRENDIZAJE.md`). La forma de mandar la variable del botón URL es inferida de la doc: confirmarla con el número
  de prueba de Meta la primera vez.
- Si Meta aprueba `presupuesto_orden` como Utility depende del revisor.
- **PostgreSQL no está implementado**: el SQL es estándar y está todo en `taller/base.py`, pero solo se probó con
  SQLite. Para varias instancias o mucho volumen, pasar a PostgreSQL (con `psycopg`) es un extra de 3-5 h.
- Los mensajes de "listo" o "error" después de cada acción van firmados con una clave por proceso: si el servidor
  se reinicia justo entre la acción y la página siguiente, ese mensaje no se muestra (la acción sí queda hecha).
- Las capturas se revisaron en Chrome a 1280 y 390 px; no se probó en Safari de iPhone.
- No hay recuperación de contraseña por mail: el dueño le pone una nueva al empleado desde "Usuarios".
- El límite de intentos también es por usuario: alguien que conozca el nombre de usuario puede bloquearle el
  login 15 minutos con 5 claves mal puestas. Es a propósito (frena que prueben claves desde muchas IP); si molesta,
  dejar solo el límite por IP en `taller/seguridad.py`.
- La cookie de sesión dura `SESION_HORAS` desde el login aunque se use todo el día: después de 12 h pide entrar
  de nuevo.

## Licencia

MIT, ver `LICENSE`.
