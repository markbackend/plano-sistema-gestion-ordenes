# Lo que aprendí para armar este plano

Investigado el 28-11-2026 en documentación oficial (Meta, FastAPI, Python) más la guía propia (`conocimiento/`,
temas 03, 04, 12, 14, 17 y 18) y el plano `plano-turnos-whatsapp` (cliente de WhatsApp, estilo base, CSRF).

## WhatsApp Cloud API: avisos de cambio de estado

Fuentes (oficiales, leídas hoy):
- https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/components.md
- https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/utility-templates/utility-templates.md
- https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/template-categorization.md
- https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/template-review.md
- https://developers.facebook.com/docs/whatsapp/pricing (vía el APRENDIZAJE del plano de turnos, revisado el 27-11-2026)

- El taller le escribe al cliente cuando cambia el estado: casi siempre pasaron más de 24 h desde que el cliente
  escribió, así que **solo se pueden mandar plantillas aprobadas** (fuera de la ventana de atención). El plano manda
  siempre plantilla: es lo seguro.
- Dos plantillas, categoría **utility** (actualización de un pedido del propio cliente, sin ofertas):
  - `estado_orden`: "Hola {{1}}, tu {{2}}, orden {{3}}, ahora está: {{4}}. Cualquier consulta respondé este mensaje."
  - `presupuesto_orden`: "Hola {{1}}, ya está el presupuesto de la orden {{2}}: {{3}} pesos. Podés verlo y
    aprobarlo con el botón." + botón URL `https://<dominio>/p/{{1}}`.
- Reglas confirmadas:
  - Cuerpo hasta 1024 caracteres; encabezado y pie 60.
  - **No puede empezar ni terminar con una variable** ("dangling parameters"), por eso las frases de arriba
    terminan con texto.
  - Al crear la plantilla se rechazan variables con `#`, `$` o `%`, llaves mal cerradas y números no correlativos
    (la regla es sobre cómo se escriben las variables, no sobre los valores que se mandan; revisado de nuevo el
    29-11-2026). Igual el monto va como `125.000,00` y la palabra "pesos" está fija en la plantilla: es más prolijo
    y no depende de esa diferencia.
  - El plano limpia saltos de línea, tabs y espacios repetidos en los valores y nunca manda uno vacío. Esa regla
    no aparece en la doc vigente (29-11-2026: ni en la referencia de mensajes ni en los códigos de error, que
    solo dicen 132018 "There's an issue with the parameters"): es una precaución, no algo confirmado.
  - Cada variable necesita un ejemplo al crear la plantilla.
- Botón URL: texto hasta 25 caracteres, URL hasta 2000, **una sola variable y al final de la URL**, máximo dos
  botones URL por plantilla; la doc de plantillas utility pide texto del botón "alfanumérico" ("Ver presupuesto"
  lo cumple). Al enviar: `{"type":"button","sub_type":"url","index":"0","parameters":[{"type":"text",
  "text":"<token>"}]}`. El valor se debe codificar (percent-encoding); el token del plano es base64url, que no lo
  necesita.
- Categoría: utility = no promocional y relacionada con un pedido/servicio del usuario. Desde abril de 2025 si Meta
  la considera marketing la aprueba como marketing (más cara). Un aviso de estado con link al presupuesto debería
  ser utility (es mi lectura: la doc no habla de talleres ni presupuestos). No agregar ofertas al texto.
- Precios: cada plantilla entregada se cobra según categoría y país (desde el 1-oct-2026 las utility se cobran
  también dentro de la ventana). Decírselo al cliente: cada cambio de estado es un mensaje pago. Por eso el plano
  deja elegir qué estados avisan (`avisar_en` en `negocio.json`). Confirmado el 29-11-2026 en
  https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing.md : desde el 1-oct-2026 las
  utility respondidas dentro de la ventana pasaron de `free_customer_service` a `regular`.
- Versión de la API: v27.0 es la vigente (changelog de Graph API, salió el 4-nov-2026). `es_AR` figura en los
  idiomas soportados de plantillas.
- Teléfonos: formato `549` + área sin 0 + número sin 15 (tema 17). El plano normaliza al cargar el cliente.
- Errores: se reutiliza el cliente del plano de turnos (timeout, un solo `httpx.Client`, reintentos solo 429/5xx con
  backoff y `Retry-After`).

## Email (alternativa a WhatsApp)

Fuente: https://docs.python.org/3/library/smtplib.html y https://docs.python.org/3/library/email.message.html

- `smtplib.SMTP(host, puerto, timeout=...)` + `starttls(context=ssl.create_default_context())` + `login`; o
  `SMTP_SSL` en el puerto 465. `EmailMessage` arma bien los acentos (UTF-8) sin hacer nada especial.
- Siempre con `timeout` (sin él puede quedar colgado). Gmail y otros piden "contraseña de aplicación".

## Páginas y seguridad (FastAPI)

Fuentes: https://fastapi.tiangolo.com/tutorial/request-files/ , https://fastapi.tiangolo.com/advanced/request-body-limits/ ,
https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html ,
https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html ,
https://cheatsheetseries.owasp.org/cheatsheets/CSV_Injection.html

- Subir archivos necesita `python-multipart`. `max_body_size` (FastAPI nuevo, comprobado en la guía con 0.164) da 413
  antes de llegar al endpoint; el límite cuenta todo el cuerpo (todos los archivos juntos). El plano además cuenta
  bytes mientras lee cada foto.
- Fotos: tipo por *magic bytes* (no por extensión ni por el Content-Type que manda el navegador), nombre aleatorio,
  y se **vuelven a guardar con Pillow**: así se borra el EXIF (los celulares guardan la ubicación GPS) y se achican a
  1600 px. Pillow corta imágenes gigantes (bomba de descompresión) con `MAX_IMAGE_PIXELS`.
- Sesiones: id aleatorio en cookie `HttpOnly`, `SameSite=Lax`, `Secure` en producción; en la base solo el SHA-256 del
  id; vencimiento por inactividad; id nuevo en cada login; logout la borra del servidor.
- CSRF: token por sesión en cada formulario POST, comparado con `compare_digest` sobre bytes.
- Contraseñas: scrypt de la librería estándar (N=2^17, r=8, p=1, `maxmem` 256 MiB, tema 03) para no depender de
  paquetes con binarios. Login con rate limit y mensaje genérico.
- Excel: un texto que empieza con `=`, `+`, `-`, `@` se ejecuta como fórmula al abrirlo (inyección CSV/fórmulas):
  openpyxl guarda como fórmula todo texto que empieza con `=`: a esas celdas se les fuerza el tipo texto
  (`data_type = "s"`), se ven igual y no se ejecutan. En un .xlsx los textos con `+`, `-` o `@` no se evalúan
  (el riesgo de esos es en CSV).
- Link de aprobación sin cuenta: token de 192 bits (`secrets.token_urlsafe(24)`), en la base solo su hash,
  vence (14 días por defecto), sirve para una sola decisión. La página manda `Referrer-Policy: no-referrer` y
  `noindex` para que el link no se filtre.

## PDF y Excel

Fuentes: https://docs.reportlab.com/reportlab/userguide/ch5_platypus/ , https://openpyxl.readthedocs.io/en/stable/

- reportlab 5.1.2 (instalado hoy): Platypus (`SimpleDocTemplate`, `Table`, `Paragraph`). Las fuentes base
  (Helvetica) cubren acentos y ñ. El texto que viene del usuario se escapa antes de ponerlo en un `Paragraph`
  (interpreta etiquetas tipo HTML).
- openpyxl 3.1.5: montos como número con formato `#,##0.00` (Excel lo muestra con coma decimal en una PC en
  español), fechas como `datetime` sin zona (Excel no acepta zona: se convierte a hora argentina antes).

## Qué no pude confirmar

- Nada se probó contra la API real de Meta ni contra un servidor SMTP real: hay versiones falsas que guardan lo que
  se habría enviado, y las pruebas verifican el JSON exacto con `httpx.MockTransport`.
- El ejemplo oficial de botón URL usa una variable con nombre; para la variable posicional `{{1}}` armé el envío
  siguiendo el mismo patrón que el cuerpo (sin `parameter_name`). Es inferencia: confirmarlo con el número de
  prueba de Meta la primera vez.
- La doc no dice nada sobre dominios o acortadores en botones URL. Usar el dominio propio del cliente.
- Si Meta va a aprobar `presupuesto_orden` como utility (depende del revisor).
- PostgreSQL: el SQL es estándar, pero el plano solo se probó con SQLite (ver README).
