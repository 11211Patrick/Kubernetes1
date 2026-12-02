import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg

PORT = int(os.environ.get("PORT", "3000"))


def connect():
    # Connection settings are read from PGHOST, PGUSER, PGDATABASE and PGPASSWORD
    return psycopg.connect(connect_timeout=5)


def ensure_table(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS pingpong (id INTEGER PRIMARY KEY, count INTEGER NOT NULL)"
    )
    conn.execute(
        "INSERT INTO pingpong (id, count) VALUES (1, 0) ON CONFLICT (id) DO NOTHING"
    )


def increment():
    with connect() as conn:
        ensure_table(conn)
        row = conn.execute(
            "UPDATE pingpong SET count = count + 1 WHERE id = 1 RETURNING count - 1"
        ).fetchone()
        return row[0]


def current():
    with connect() as conn:
        ensure_table(conn)
        row = conn.execute("SELECT count FROM pingpong WHERE id = 1").fetchone()
        return row[0]


class Handler(BaseHTTPRequestHandler):
    def send_text(self, status, text):
        body = text.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]

        if path == "/healthz":
            self.send_text(200, "ok")
            return

        try:
            if path == "/":
                self.send_text(200, f"pong {increment()}")
            elif path == "/pings":
                self.send_text(200, str(current()))
            else:
                self.send_text(404, "Not found")
        except psycopg.Error as e:
            print(f"Database error: {e}", flush=True)
            self.send_text(503, "Database unavailable")


if __name__ == "__main__":
    print(f"Server started in port {PORT}", flush=True)
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()