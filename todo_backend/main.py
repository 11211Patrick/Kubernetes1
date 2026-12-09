import json
import logging
import os
import sys
import urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler

import psycopg

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s level=%(levelname)s %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("todo-backend")


def require_env(name):
    value = os.environ.get(name)
    if not value:
        sys.exit(f"Missing required environment variable: {name}")
    return value


PORT = int(require_env("PORT"))
MAX_LENGTH = int(require_env("TODO_MAX_LENGTH"))
REDIRECT_URL = require_env("REDIRECT_URL")

# psycopg reads these automatically; check them here so a missing one fails fast
for name in ("PGHOST", "PGUSER", "PGDATABASE", "PGPASSWORD"):
    require_env(name)

initialized = False


def connect():
    return psycopg.connect(connect_timeout=3)


def ensure_table(conn):
    global initialized
    if initialized:
        return
    conn.execute(
        "CREATE TABLE IF NOT EXISTS todos ("
        "  id SERIAL PRIMARY KEY,"
        "  content TEXT NOT NULL,"
        "  created_at TIMESTAMPTZ NOT NULL DEFAULT now()"
        ")"
    )
    initialized = True


def list_todos():
    with connect() as conn:
        ensure_table(conn)
        rows = conn.execute("SELECT content FROM todos ORDER BY id").fetchall()
        return [row[0] for row in rows]


def add_todo(content):
    with connect() as conn:
        ensure_table(conn)
        row = conn.execute("INSERT INTO todos (content) VALUES (%s) RETURNING id", (content,)).fetchone()
        return row[0]


def preview(text, limit=50):
    shortened = text if len(text) <= limit else text[:limit] + "..."
    return json.dumps(shortened, ensure_ascii=False)

def database_ready():
    try:
        with psycopg.connect(connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except psycopg.Error:
        return False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        if getattr(self, "path", "") in ("/healthz", "/ready"):
            return
        log.info("event=http_request client=%s request=%s", self.address_string(), json.dumps(format % args))

    def send(self, status, content_type, body, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/healthz":
            body = b"ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/ready":
            if database_ready():
                self.send(200, "text/plain; charset=utf-8", b"ready\n")
            else:
                self.send(503, "text/plain; charset=utf-8", b"database not ready\n")
            return
        
        if self.path != "/todos":
            self.send(404, "text/plain; charset=utf-8", b"Not found\n")
            return
        try:
            body = json.dumps(list_todos()).encode("utf-8")
            self.send(200, "application/json", body)
        except psycopg.Error as e:
            log.error("event=database_error operation=list error=%s", json.dumps(str(e)))
            self.send(503, "text/plain; charset=utf-8", b"Database unavailable\n")

    def do_POST(self):
        if self.path != "/todos":
            self.send(404, "text/plain; charset=utf-8", b"Not found\n")
            return

        length = int(self.headers.get("Content-Length", 0))
        data = self.rfile.read(length).decode("utf-8")
        form = urllib.parse.parse_qs(data)
        todo = form.get("todo", [""])[0].strip()

        log.info("event=todo_received length=%d todo=%s", len(todo), preview(todo))

        if not todo:
            log.warning("event=todo_rejected reason=empty")
            self.send(400, "text/plain; charset=utf-8", b"Todo must not be empty\n")
            return

        if len(todo) > MAX_LENGTH:
            log.warning("event=todo_rejected reason=too_long length=%d max=%d todo=%s",
                        len(todo), MAX_LENGTH, preview(todo))
            self.send(400, "text/plain; charset=utf-8",
                      f"Todo must be at most {MAX_LENGTH} characters\n".encode("utf-8"))
            return

        try:
            todo_id = add_todo(todo)
        except psycopg.Error as e:
            log.error("event=database_error operation=create error=%s", json.dumps(str(e)))
            self.send(503, "text/plain; charset=utf-8", b"Database unavailable\n")
            return

        log.info("event=todo_created id=%d todo=%s", todo_id, json.dumps(todo, ensure_ascii=False))
        self.send(303, "text/plain; charset=utf-8", b"Created\n", {"Location": REDIRECT_URL})


server = HTTPServer(("0.0.0.0", PORT), Handler)
log.info("event=server_started port=%d", PORT)
server.serve_forever()