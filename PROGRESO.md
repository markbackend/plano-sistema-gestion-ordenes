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
