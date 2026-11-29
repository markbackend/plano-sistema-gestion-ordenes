"""SQLite: esquema, conexiones y transacciones.

Una conexión nueva por operación (FastAPI atiende en varios hilos), WAL para que leer no frene a escribir,
`busy_timeout` para esperar en vez de dar "database is locked" y `BEGIN IMMEDIATE` en las escrituras que primero
leen y después deciden (cambios de estado), así dos pedidos simultáneos no se pisan.
"""

import sqlite3
from contextlib import contextmanager
from pathlib import Path

ESQUEMA = """
CREATE TABLE IF NOT EXISTS usuarios (
  id INTEGER PRIMARY KEY,
  usuario TEXT NOT NULL UNIQUE COLLATE NOCASE,
  nombre TEXT NOT NULL,
  rol TEXT NOT NULL CHECK (rol IN ('dueno', 'empleado')),
  clave_hash TEXT NOT NULL,
  activo INTEGER NOT NULL DEFAULT 1,
  creado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sesiones (
  id_hash TEXT PRIMARY KEY,
  usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
  csrf TEXT NOT NULL,
  creada TEXT NOT NULL,
  ultima TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS intentos_login (
  clave TEXT NOT NULL,
  fecha TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_intentos ON intentos_login(clave, fecha);
CREATE TABLE IF NOT EXISTS clientes (
  id INTEGER PRIMARY KEY,
  nombre TEXT NOT NULL,
  nombre_busqueda TEXT NOT NULL,
  telefono TEXT NOT NULL DEFAULT '',
  email TEXT NOT NULL DEFAULT '',
  documento TEXT NOT NULL DEFAULT '',
  notas TEXT NOT NULL DEFAULT '',
  avisos TEXT NOT NULL DEFAULT 'whatsapp' CHECK (avisos IN ('whatsapp', 'email', 'ninguno')),
  creado TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_clientes_tel ON clientes(telefono);
CREATE TABLE IF NOT EXISTS equipos (
  id INTEGER PRIMARY KEY,
  cliente_id INTEGER NOT NULL REFERENCES clientes(id),
  identificador TEXT NOT NULL DEFAULT '',
  datos TEXT NOT NULL DEFAULT '{}',
  creado TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_equipos_ident ON equipos(identificador) WHERE identificador <> '';
CREATE INDEX IF NOT EXISTS ix_equipos_cliente ON equipos(cliente_id);
CREATE TABLE IF NOT EXISTS ordenes (
  id INTEGER PRIMARY KEY,
  equipo_id INTEGER NOT NULL REFERENCES equipos(id),
  cliente_id INTEGER NOT NULL REFERENCES clientes(id),
  estado TEXT NOT NULL DEFAULT 'recibido',
  falla TEXT NOT NULL DEFAULT '',
  observaciones TEXT NOT NULL DEFAULT '',
  diagnostico TEXT NOT NULL DEFAULT '',
  datos TEXT NOT NULL DEFAULT '{}',
  iva TEXT NOT NULL DEFAULT '0',
  creada TEXT NOT NULL,
  actualizada TEXT NOT NULL,
  creada_por INTEGER REFERENCES usuarios(id),
  entregada TEXT,
  token_hash TEXT UNIQUE,
  token_vence TEXT,
  presupuesto_enviado TEXT,
  decision TEXT NOT NULL DEFAULT '' CHECK (decision IN ('', 'pendiente', 'aprobado', 'rechazado')),
  decision_fecha TEXT,
  decision_comentario TEXT NOT NULL DEFAULT '',
  total_aprobado INTEGER
);
CREATE INDEX IF NOT EXISTS ix_ordenes_estado ON ordenes(estado, id);
CREATE INDEX IF NOT EXISTS ix_ordenes_creada ON ordenes(creada);
CREATE INDEX IF NOT EXISTS ix_ordenes_cliente ON ordenes(cliente_id);
CREATE TABLE IF NOT EXISTS items (
  id INTEGER PRIMARY KEY,
  orden_id INTEGER NOT NULL REFERENCES ordenes(id) ON DELETE CASCADE,
  tipo TEXT NOT NULL CHECK (tipo IN ('mano_obra', 'repuesto')),
  descripcion TEXT NOT NULL,
  cantidad TEXT NOT NULL,
  precio INTEGER NOT NULL CHECK (precio >= 0)
);
CREATE INDEX IF NOT EXISTS ix_items_orden ON items(orden_id);
CREATE TABLE IF NOT EXISTS fotos (
  id INTEGER PRIMARY KEY,
  orden_id INTEGER NOT NULL REFERENCES ordenes(id) ON DELETE CASCADE,
  archivo TEXT NOT NULL UNIQUE,
  ancho INTEGER NOT NULL,
  alto INTEGER NOT NULL,
  bytes INTEGER NOT NULL,
  subida TEXT NOT NULL,
  usuario_id INTEGER REFERENCES usuarios(id)
);
CREATE INDEX IF NOT EXISTS ix_fotos_orden ON fotos(orden_id);
CREATE TABLE IF NOT EXISTS registro (
  id INTEGER PRIMARY KEY,
  fecha TEXT NOT NULL,
  usuario_id INTEGER REFERENCES usuarios(id),
  actor TEXT NOT NULL,
  entidad TEXT NOT NULL,
  entidad_id INTEGER,
  orden_id INTEGER,
  accion TEXT NOT NULL,
  detalle TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_registro_orden ON registro(orden_id, id);
CREATE TABLE IF NOT EXISTS avisos (
  id INTEGER PRIMARY KEY,
  orden_id INTEGER NOT NULL REFERENCES ordenes(id),
  fecha TEXT NOT NULL,
  evento TEXT NOT NULL,
  canal TEXT NOT NULL,
  destino TEXT NOT NULL,
  texto TEXT NOT NULL,
  estado TEXT NOT NULL CHECK (estado IN ('enviando', 'enviado', 'simulado', 'error', 'sin_destino')),
  detalle TEXT NOT NULL DEFAULT '',
  id_externo TEXT
);
CREATE INDEX IF NOT EXISTS ix_avisos_orden ON avisos(orden_id, id);
"""


class Base:
    def __init__(self, ruta: Path | str):
        self.ruta = str(ruta)
        if self.ruta != ":memory:":
            Path(self.ruta).parent.mkdir(parents=True, exist_ok=True)
        with self.conexion() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(ESQUEMA)

    @contextmanager
    def conexion(self):
        c = sqlite3.connect(self.ruta, timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=10000")
        try:
            yield c
        finally:
            c.close()

    @contextmanager
    def transaccion(self):
        """BEGIN IMMEDIATE: toma el lock de escritura antes de leer. COMMIT al salir, ROLLBACK si hay excepción."""
        with self.conexion() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                yield c
            except BaseException:
                c.execute("ROLLBACK")
                raise
            c.execute("COMMIT")

    def uno(self, sql: str, parametros: tuple = ()) -> sqlite3.Row | None:
        with self.conexion() as c:
            return c.execute(sql, parametros).fetchone()

    def todos(self, sql: str, parametros: tuple = ()) -> list[sqlite3.Row]:
        with self.conexion() as c:
            return c.execute(sql, parametros).fetchall()
