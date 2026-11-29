# Progreso del plano

- [x] 0. Carpeta vacía: se empieza de cero (28-11-2026).
- [x] 1a. Guía leída: INDICE, temas 03, 04, 17, 18. Plano de referencia: plano-turnos-whatsapp (WhatsApp, estilo, CSRF).
- [x] 1b. .venv creado y dependencias instaladas (fastapi 0.165, reportlab 5.1.2, openpyxl 3.1.5, pillow 13).
- [x] 1c. APRENDIZAJE.md
- [x] 2. Código (taller/: config, formato, negocio, base, seguridad, ordenes, avisos, fotos, documentos, paginas, app, datos_demo)
- [x] 3. Pruebas (107 pasan) + demo.py (1 s)
- [x] 4a. Servidor real en 8791 + pedidos.py + capturas (salidas/). Agregado: control de cliente duplicado por teléfono/email; pruebas ajustadas (109 pasan).
- [x] 4b. Instalación limpia OK (109 pasan, demo 1,4 s). Servidor real: pedidos y capturas 1280/390 de 13 páginas, clic en Enviar presupuesto y Aprobar OK.
  Arreglos: mensajes ?aviso= firmados con HMAC (suplantación de texto), texto del WhatsApp ("desde este link"), Procfile --forwarded-allow-ips. 110 pasan.
- [x] 4c. revisar_entrega: sin problemas. Instalación limpia repetida con el código final: 110 pasan, demo 1,2 s.
- [x] 5. README, PLANO.json, ESTADO.json, LICENSE, .gitignore
- [x] 6. Git: commit inicial en main + remote origin (sin push)

## Revisión (29-11-2026)

Revisión hecha por alguien que no lo construyó: lectura completa del código, instalación limpia, bugs con prueba
antes del arreglo, doc de Meta contra la vigente y capturas.

- **Instalación limpia** (`git clone` en `salidas/revision`, venv nuevo, Python 3.12.10): los pasos del README
  andan tal cual. 110 pasan, demo en 1,4 s. `python -m taller.datos_demo` + uvicorn: OK.
- **Bugs encontrados y arreglados** (cada uno con su prueba en `tests/test_revision.py`, 9 fallaban antes):
  1. Con `presupuestado` fuera de `avisar_en`, en modo real **igual se mandaba el WhatsApp** (y se cobraba), mientras
     la página decía "copiá el link y mandáselo". Ahora solo se registra el texto con el link (`enviar=False`).
  2. El link de aprobación duraba `LINK_DIAS` (14) y el presupuesto dice "válido por 7 días": **el cliente podía
     aprobar el día 10 un precio vencido**. Ahora vence con el presupuesto (el menor de los dos).
  3. Buscar un teléfono como lo escribe la gente (`0351 15 512-3456`) no encontraba nada (en la base es `549...`).
  4. `iva_por_defecto` fuera de 0/10,5/21/27 se aceptaba y después el selector de IVA no lo mostraba;
     `validez_presupuesto_dias` tampoco se validaba.
  5. Editar la orden o el vehículo no guardaba **el antes y el después** que promete el README.
  6. Ítems absurdos (999999 x $ 1.000 millones) desbordaban el INTEGER de SQLite al aprobar: error 500.
     Ahora hay tope de mil millones por ítem y por presupuesto.
  7. Km como texto en el Excel (no se suman) y sin punto de miles en el PDF de la orden.
- **Capturas** (`salidas/capturas-revision/`, 1280 y 390 px, 13 páginas, dueño y empleado): ancho 390 en todas.
  Clic real en "Enviar presupuesto" (orden en diagnóstico) y "Aprobar presupuesto" (página pública): OK.
  Arreglado: en el celular el tipo de ítem quedaba a la derecha del monto en algunas filas y abajo en otras;
  después de enviar el presupuesto el mensaje mandaba a ver un aviso que todavía no estaba (sale en segundo plano);
  la página pública dice hasta qué fecha vale.
- **Meta (doc vigente, 29-11-2026)**: v27.0 es la versión actual, `es_AR` soportado, cuerpo posicional sin
  `parameter_name` confirmado, cobro de utility dentro de la ventana desde el 1-oct-2026 confirmado. La regla de
  `#`, `$`, `%` es para cómo se escriben las variables, no para los valores; la de saltos de línea no figura (queda
  como precaución). El botón URL posicional sigue siendo inferencia.
- **Docs**: el README decía que del link solo se guarda el hash; también queda en el texto del aviso (para
  reenviarlo a mano). Agregados los límites conocidos (bloqueo de login por usuario, cookie de 12 h).
- **Resultado**: 121 pasan, 0 fallan.
