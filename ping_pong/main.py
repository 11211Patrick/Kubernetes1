import os
from http.server import HTTPServer, BaseHTTPRequestHandler

import psycopg

PORT = int(os.environ.get("PORT", "3000"))

initialized = False


def connect():
    # Connection settings come from the PGHOST, PGUSER, PGPASSWORD and PGDATABASE environment variables
    return psycopg.connect(connect_timeout=3)


def ensure_table(conn):
    global initialized
    if initialized:
        return
    conn.execute("CREATE TABLE IF NOT EXISTS pingpong (id INTEGER PRIMARY KEY, count INTEGER NOT NULL)")
    conn.execute("INSERT INTO pingpong (id, count) VALUES (1, 0) ON CONFLICT (id) DO NOTHING")
    initialized = True


def increment():
    with connect() as conn:
        ensure_table(conn)
        row = conn.execute("UPDATE pingpong SET count = count + 1 WHERE id = 1 RETURNING count - 1").fetchone()
        return row[0]


def current_count():
    with connect() as conn:
        ensure_table(conn)
        row = conn.execute("SELECT count FROM pingpong WHERE id = 1").fetchone()
        return row[0]


class Handler(BaseHTTPRequestHandler):
    def send(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            self.send(200, b"ok\n")
            return
        try:
            if self.path == "/pingpong":
                self.send(200, f"pong {increment()}\n".encode("utf-8"))
            elif self.path == "/pings":
                self.send(200, f"{current_count()}\n".encode("utf-8"))
            else:
                self.send(404, b"Not found\n")
        except psycopg.Error as e:
            print(f"Database error: {e}", flush=True)
            self.send(503, b"Database unavailable\n")


server = HTTPServer(("0.0.0.0", PORT), Handler)
print(f"Server started in port {PORT}", flush=True)
server.serve_forever()