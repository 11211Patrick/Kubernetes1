import html
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import HTTPServer, BaseHTTPRequestHandler


def require_env(name):
    value = os.environ.get(name)
    if not value:
        sys.exit(f"Missing required environment variable: {name}")
    return value


PORT = int(require_env("PORT"))
TODO_BACKEND_URL = require_env("TODO_BACKEND_URL")
TODO_POST_URL = require_env("TODO_POST_URL")
TODO_MAX_LENGTH = int(require_env("TODO_MAX_LENGTH"))
IMAGE_DIR = require_env("IMAGE_DIR")
IMAGE_URL = require_env("IMAGE_URL")
CACHE_SECONDS = int(require_env("CACHE_SECONDS"))
IMAGE_PATH = os.path.join(IMAGE_DIR, "image.jpg")
TODO_BACKEND_READY_URL = require_env("TODO_BACKEND_READY_URL")
HEALTHY = True

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Todo app</title>
  <style>
    body {{ font-family: sans-serif; max-width: 700px; margin: 40px auto; padding: 0 16px; color: #333; }}
    h1, h2 {{ text-align: center; }}
    .image {{ display: block; margin: 0 auto 32px; width: 300px; height: 300px; object-fit: cover; border-radius: 8px; }}
    .form {{ display: flex; gap: 8px; margin-bottom: 24px; }}
    .form input {{ flex: 1; padding: 10px; font-size: 16px; border: 2px solid #5cb85c; border-radius: 4px; }}
    .form button {{ padding: 10px 20px; font-size: 16px; background: #5cb85c; color: white; border: none; border-radius: 4px; cursor: pointer; }}
    ul {{ list-style: none; padding: 0; }}
    li {{ display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 14px; margin-bottom: 8px; background: #f7f7f7; border-left: 4px solid #5cb85c; }}
    li.done {{ background: #eeeeee; border-left-color: #999999; }}
    li.done .content {{ text-decoration: line-through; color: #888888; }}
    .status {{ color: #3c763d; font-weight: bold; }}
    .mark-done {{ padding: 6px 12px; font-size: 14px; background: #337ab7; color: white; border: none; border-radius: 4px; cursor: pointer; }}    .error {{ color: #c0392b; text-align: center; }}
    .break {{ text-align: center; margin-top: 32px; }}
    .break button {{ padding: 10px 20px; font-size: 16px; background: #c0392b; color: white; border: none; border-radius: 4px; cursor: pointer; }}
  </style>
</head>
<body>
  <h1>Todo app</h1>
  <p>Deployed with GitOps to staging and production</p>
  <img class="image" src="/image" alt="Random image">

  <form class="form" action="{post_url}" method="POST">
    <input type="text" name="todo" maxlength="{max_length}" required placeholder="Enter a new todo (max {max_length} characters)">
    <button type="submit">Send</button>
  </form>
  
  <h2>Todos</h2>
  {todo_section}
  <form class="break" method="post" action="/break">
    <button type="submit">break the app</button>
  </form>
  <script>
    // An HTML form can only send GET or POST, so "Mark done" sends PUT /todos/<id> with fetch.
    document.querySelectorAll(".mark-done").forEach(function (button) {{
      button.addEventListener("click", function () {{
        button.disabled = true;
        fetch({todos_url} + "/" + button.dataset.id, {{ method: "PUT" }})
          .then(function (response) {{
            if (!response.ok) {{
              throw new Error("status " + response.status);
            }}
            location.reload();
          }})
          .catch(function (error) {{
            button.disabled = false;
            alert("Could not mark the todo as done: " + error.message);
          }});
      }});
    }});
  </script>
</body>
</html>
"""


def fetch_todos():
    with urllib.request.urlopen(TODO_BACKEND_URL, timeout=3) as resp:
        return json.loads(resp.read().decode("utf-8"))


def render_todo(todo):
    content = html.escape(todo["content"])
    if todo["done"]:
        return (f'    <li class="done"><span class="content">{content}</span>'
                f'<span class="status">Done</span></li>')
    return (f'    <li><span class="content">{content}</span>'
            f'<button type="button" class="mark-done" data-id="{int(todo["id"])}">Mark done</button></li>')


def render_page():
    try:
        todos = fetch_todos()
        items = "\n".join(render_todo(todo) for todo in todos)
        todo_section = f"  <ul>\n{items}\n  </ul>"
    except Exception as e:
        print(f"Failed to fetch todos: {e}", flush=True)
        todo_section = '  <p class="error">Could not load todos.</p>'
    return PAGE.format(
        post_url=html.escape(TODO_POST_URL),
        todos_url=json.dumps(TODO_POST_URL),
        max_length=TODO_MAX_LENGTH,
        todo_section=todo_section,
    )


download_lock = threading.Lock()


def download_image():
    if not download_lock.acquire(blocking=False):
        return
    try:
        os.makedirs(IMAGE_DIR, exist_ok=True)
        tmp = IMAGE_PATH + ".tmp"
        with urllib.request.urlopen(IMAGE_URL, timeout=30) as resp, open(tmp, "wb") as f:
            f.write(resp.read())
        os.replace(tmp, IMAGE_PATH)
        print("Downloaded a new image", flush=True)
    except Exception as e:
        print(f"Image download failed: {e}", flush=True)
    finally:
        download_lock.release()

def backend_ready():
    try:
        with urllib.request.urlopen(TODO_BACKEND_READY_URL, timeout=2) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError):
        return False


FAILURE_PAGE = b"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>System Failure</title></head>
<body>
<h1>System Failure</h1>
<p>The Todo App is currently unhealthy. Please wait for recovery.</p>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def send(self, status, content_type, body, no_cache=False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if no_cache:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_simple(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        if getattr(self, "path", "") in ("/healthz", "/ready"):
            return
        super().log_message(format, *args)

    def do_GET(self):
        path = self.path.split("?", 1)[0]

        if path == "/healthz":
            if HEALTHY:
                self.send_simple(200, "text/plain; charset=utf-8", b"ok")
            else:
                self.send_simple(500, "text/plain; charset=utf-8", b"unhealthy")
            return

        if path == "/ready":
            if backend_ready():
                self.send_simple(200, "text/plain; charset=utf-8", b"ready")
            else:
                self.send_simple(503, "text/plain; charset=utf-8", b"backend not ready")
            return

        if not HEALTHY:
            self.send_simple(500, "text/html; charset=utf-8", FAILURE_PAGE)
            return
        
        if self.path == "/":
            self.send(200, "text/html; charset=utf-8", render_page().encode("utf-8"))

        elif self.path == "/image":
            if not os.path.exists(IMAGE_PATH):
                download_image()
            if not os.path.exists(IMAGE_PATH):
                self.send(503, "text/plain; charset=utf-8", b"Image not available\n")
                return

            expired = time.time() - os.path.getmtime(IMAGE_PATH) > CACHE_SECONDS
            with open(IMAGE_PATH, "rb") as f:
                body = f.read()
            self.send(200, "image/jpeg", body, no_cache=True)

            if expired:
                threading.Thread(target=download_image, daemon=True).start()

        elif self.path == "/shutdown":
            self.send(200, "text/plain; charset=utf-8", b"Shutting down\n")
            print("Shutdown requested", flush=True)
            os._exit(1)

        else:
            self.send(404, "text/plain; charset=utf-8", b"Not found\n")

    def do_POST(self):
        global HEALTHY
        if self.path == "/break":
            HEALTHY = False
            print("event=app_broken reason=break_button", flush=True)
            self.send_response(303)
            self.send_header("Location", "/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_simple(404, "text/plain; charset=utf-8", b"Not found")


server = HTTPServer(("0.0.0.0", PORT), Handler)
print(f"Server started in port {PORT}", flush=True)
server.serve_forever()