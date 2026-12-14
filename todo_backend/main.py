import json
import asyncio
import threading

import nats
import logging
import os
import re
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
NATS_URL = require_env("NATS_URL")
NATS_SUBJECT = require_env("NATS_SUBJECT")

# psycopg reads these automatically; check them here so a missing one fails fast
for name in ("PGHOST", "PGUSER", "PGDATABASE", "PGPASSWORD"):
    require_env(name)

# PUT /todos/<id>, where <id> is a number
TODO_PATH = re.compile(r"^/todos/(\d+)$")
# The largest value of the SERIAL (integer) column
MAX_ID = 2**31 - 1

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
    # Added in 4.5. An existing table gets the column, with done = false for the old rows.
    conn.execute("ALTER TABLE todos ADD COLUMN IF NOT EXISTS done BOOLEAN NOT NULL DEFAULT FALSE")
    initialized = True


def list_todos():
    with connect() as conn:
        ensure_table(conn)
        rows = conn.execute("SELECT id, content, done FROM todos ORDER BY id").fetchall()
        return [{"id": row[0], "content": row[1], "done": row[2]} for row in rows]


def add_todo(content):
    with connect() as conn:
        ensure_table(conn)
        row = conn.execute("INSERT INTO todos (content) VALUES (%s) RETURNING id", (content,)).fetchone()
        return row[0]

def mark_done(todo_id):
    with connect() as conn:
        ensure_table(conn)
        row = conn.execute(
            "UPDATE todos SET done = TRUE WHERE id = %s RETURNING id, content, done", (todo_id,)
        ).fetchone()
        if row is None:
            return None
        return {"id": row[0], "content": row[1], "done": row[2]}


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

class NatsPublisher:
    # The HTTP server is not asyncio-based, but the NATS client is.
    # The client therefore runs in its own thread with its own event loop,
    # and the request handlers hand messages over to that thread.
    def __init__(self, url):
        self.url = url
        self.nc = None
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        asyncio.run_coroutine_threadsafe(self.connect(), self.loop)

    async def connect(self):
        async def disconnected():
            log.warning("event=nats_disconnected")

        async def reconnected():
            log.info("event=nats_reconnected")

        async def error(e):
            log.warning("event=nats_error error=%s", json.dumps(str(e)))

        while True:
            try:
                self.nc = await nats.connect(
                    self.url,
                    max_reconnect_attempts=-1,
                    disconnected_cb=disconnected,
                    reconnected_cb=reconnected,
                    error_cb=error,
                )
                log.info("event=nats_connected url=%s", self.url)
                return
            except Exception as e:
                log.warning("event=nats_connect_failed error=%s", json.dumps(str(e)))
                await asyncio.sleep(5)

    def publish(self, subject, message):
        nc = self.nc
        if nc is None or not nc.is_connected:
            log.warning("event=nats_publish_skipped reason=not_connected todo_event=%s", message["event"])
            return
        payload = json.dumps(message).encode("utf-8")
        future = asyncio.run_coroutine_threadsafe(nc.publish(subject, payload), self.loop)
        try:
            future.result(timeout=2)
            log.info("event=todo_published subject=%s todo_event=%s", subject, message["event"])
        except Exception as e:
            log.warning("event=nats_publish_failed error=%s", json.dumps(str(e)))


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
        nats_publisher.publish(NATS_SUBJECT, {"event": "created", "todo": {"id": todo_id, "content": todo, "done": False}})
        self.send(303, "text/plain; charset=utf-8", b"Created\n", {"Location": REDIRECT_URL})

    def do_PUT(self):
        # The request body is not used, but it is read so that it does not stay in the connection
        length = int(self.headers.get("Content-Length", 0))
        if length:
            self.rfile.read(length)

        match = TODO_PATH.match(self.path)
        if not match or int(match.group(1)) > MAX_ID:
            self.send(404, "text/plain; charset=utf-8", b"Not found\n")
            return
        todo_id = int(match.group(1))

        try:
            todo = mark_done(todo_id)
        except psycopg.Error as e:
            log.error("event=database_error operation=update error=%s", json.dumps(str(e)))
            self.send(503, "text/plain; charset=utf-8", b"Database unavailable\n")
            return

        if todo is None:
            log.warning("event=todo_not_found id=%d", todo_id)
            self.send(404, "text/plain; charset=utf-8", b"Todo not found\n")
            return

        log.info("event=todo_done id=%d todo=%s", todo_id, preview(todo["content"]))
        nats_publisher.publish(NATS_SUBJECT, {"event": "done", "todo": todo})
        self.send(200, "application/json", json.dumps(todo).encode("utf-8"))


nats_publisher = NatsPublisher(NATS_URL)
server = HTTPServer(("0.0.0.0", PORT), Handler)
log.info("event=server_started port=%d", PORT)
server.serve_forever()