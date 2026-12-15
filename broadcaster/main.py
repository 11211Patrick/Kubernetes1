import asyncio
import json
import logging
import os
import socket
import sys
import urllib.request

import nats

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s level=%(levelname)s %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("broadcaster")


def require_env(name):
    value = os.environ.get(name)
    if not value:
        sys.exit(f"Missing required environment variable: {name}")
    return value


NATS_URL = require_env("NATS_URL")
NATS_SUBJECT = require_env("NATS_SUBJECT")
NATS_QUEUE = require_env("NATS_QUEUE")
# log: only write the messages to the log; forward: send them to GENERIC_URL
BROADCASTER_MODE = require_env("BROADCASTER_MODE")
if BROADCASTER_MODE not in ("log", "forward"):
    sys.exit(f"BROADCASTER_MODE must be 'log' or 'forward', not {BROADCASTER_MODE!r}")
GENERIC_URL = require_env("GENERIC_URL") if BROADCASTER_MODE == "forward" else None

# The pod name, so that the logs show which replica forwarded a message
POD = socket.gethostname()


def format_message(event):
    todo = event["todo"]
    if event["event"] == "created":
        return f"A todo was created: {todo['content']}"
    if event["event"] == "done":
        return f"A todo was marked as done: {todo['content']}"
    return None


def send_to_generic(text):
    body = json.dumps({"user": "bot", "message": text}).encode("utf-8")
    request = urllib.request.Request(
        GENERIC_URL, data=body, method="POST", headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.status


async def handle(msg):
    try:
        event = json.loads(msg.data)
        text = format_message(event)
        todo_id = event["todo"].get("id")
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        log.warning("event=message_invalid pod=%s error=%s", POD, json.dumps(str(e)))
        return

    if text is None:
        log.warning("event=message_ignored pod=%s todo_event=%s", POD, json.dumps(event.get("event")))
        return

    if BROADCASTER_MODE == "log":
        log.info("event=message_logged pod=%s todo_event=%s todo_id=%s message=%s",
                 POD, event["event"], todo_id, json.dumps(text))
        return

    try:
        # urllib blocks, so it runs in a worker thread and does not stop the event loop
        status = await asyncio.to_thread(send_to_generic, text)
        log.info("event=message_forwarded pod=%s todo_event=%s todo_id=%s status=%d",
                 POD, event["event"], todo_id, status)
    except Exception as e:
        log.warning("event=forward_failed pod=%s todo_event=%s todo_id=%s error=%s",
                    POD, event["event"], todo_id, json.dumps(str(e)))

async def main():
    async def disconnected():
        log.warning("event=nats_disconnected pod=%s", POD)

    async def reconnected():
        log.info("event=nats_reconnected pod=%s", POD)

    async def error(e):
        log.warning("event=nats_error pod=%s error=%s", POD, json.dumps(str(e)))

    while True:
        try:
            nc = await nats.connect(
                NATS_URL,
                max_reconnect_attempts=-1,
                disconnected_cb=disconnected,
                reconnected_cb=reconnected,
                error_cb=error,
            )
            break
        except Exception as e:
            log.warning("event=nats_connect_failed pod=%s error=%s", POD, json.dumps(str(e)))
            await asyncio.sleep(5)

    # All replicas join the same queue group, so NATS delivers each message to only one of them
    await nc.subscribe(NATS_SUBJECT, queue=NATS_QUEUE, cb=handle)
    log.info("event=subscribed pod=%s subject=%s queue=%s mode=%s",
             POD, NATS_SUBJECT, NATS_QUEUE, BROADCASTER_MODE)

    # Keep running; the subscription handles the messages
    await asyncio.Event().wait()


asyncio.run(main())