# Broadcaster

The broadcaster handles the events of the todos from NATS. When a todo is created or marked as done, the todo backend publishes an event to NATS, and the broadcaster turns it into a message. Depending on `BROADCASTER_MODE`, it either sends the message to the external chat service at `GENERIC_URL`, or only writes it to the log.

Its Kubernetes manifests are in the repository [Kubernetes1-config](https://github.com/11211Patrick/Kubernetes1-config), in the directory `base/broadcaster`. It runs with 6 replicas in both environments of the local k3d cluster:

| Environment | Namespace | `BROADCASTER_MODE` | What happens to a message |
|---|---|---|---|
| Staging | `staging` | `log` | Written to the log as `message_logged`; nothing is sent to any external service |
| Production | `production` | `forward` | Sent to `GENERIC_URL` and logged as `message_forwarded` |

## How it works

```text
todo backend → NATS subject "todos" → queue group "broadcaster" picks one of the 6 replicas → event formatted as a message → BROADCASTER_MODE=forward: POST to GENERIC_URL, BROADCASTER_MODE=log: write to the log
```

The backend publishes events like these (see `../todo_backend/README.md`):

```json
{"event": "created", "todo": {"id": 3, "content": "Buy milk", "done": false}}
{"event": "done", "todo": {"id": 3, "content": "Buy milk", "done": true}}
```

The broadcaster turns each event into a sentence:

| Event | Message |
|---|---|
| `created` | `A todo was created: <content>` |
| `done` | `A todo was marked as done: <content>` |

In the mode `forward`, the message is sent in the "Generic" format:

```json
{"user": "bot", "message": "A todo was created: Buy milk"}
```

In the mode `log`, the same message is written to the log instead, and no HTTP request is made:

```
level=INFO event=message_logged pod=broadcaster-dep-85dbb4c6b5-blk5f todo_event=created todo_id=1 message="A todo was created: Buy milk"
```

Messages that are not valid JSON, or have an unknown event, are logged and skipped in both modes.

The whole program uses `asyncio`, like the NATS client `nats-py`. The HTTP request to the external service uses `urllib`, which blocks, so it runs in a worker thread with `asyncio.to_thread`, and the event loop keeps serving the NATS connection in the meantime.

## Scaling without duplicates

With a normal subscription, every subscriber receives every message. With 6 replicas, each event would then be handled 6 times.

All replicas therefore subscribe to the subject `NATS_SUBJECT` (`todos`) as members of the same queue group `NATS_QUEUE` (`broadcaster`). NATS delivers each message to only one member of a queue group, chosen at random, so each event is handled once, no matter how many replicas are running.

Each environment has its own NATS, so the events of staging and production never mix.

## Delivery guarantees

Messages may be lost, but they are never sent twice:

- Core NATS delivers a message at most once, only to subscribers that are connected when it is published. An event published while no broadcaster is connected, for example during a restart, is lost.
- If the request to the external service fails, it is logged as `forward_failed` and not retried. A failed request may still have reached the service, for example when only the response was lost, so a retry could create a duplicate.

A missing notification is acceptable, but a duplicate is not. Delivering every message exactly once would need the persistence, acknowledgements and deduplication of NATS JetStream.

## Configuration

The ConfigMap `broadcaster-config` (`base/broadcaster/configmap.yaml` in Kubernetes1-config) and the Secret `broadcaster-secret` are passed to the container with `envFrom`:

| Variable | Source | Value |
|---|---|---|
| `NATS_URL` | ConfigMap | `nats://nats:4222`, the Service created by the NATS Helm chart |
| `NATS_SUBJECT` | ConfigMap | `todos`, the same subject that the backend publishes to |
| `NATS_QUEUE` | ConfigMap | `broadcaster`, the queue group shared by all replicas |
| `BROADCASTER_MODE` | ConfigMap | `log` or `forward`. The base sets `log`; the production overlay patches it to `forward` |
| `GENERIC_URL` | Secret | the URL of the external service; required only in the mode `forward` |

The program stops at startup if a required variable is missing, or if `BROADCASTER_MODE` is neither `log` nor `forward`.

The default mode is `log`, so that an environment sends messages to an external service only when it explicitly asks for it. Only production does, with a patch in `overlays/production/kustomization.yaml` of Kubernetes1-config.

`GENERIC_URL` is kept in a Secret, which is not included in the repository, because anyone who knows a webhook URL can post messages to it. It was tested with a URL from [webhook.site](https://webhook.site), which lists every request it receives. The Secret exists only in production:

```bash
kubectl create secret generic broadcaster-secret -n production --from-literal=GENERIC_URL=<url-of-the-chat-service>
```

The deployment refers to the Secret with `optional: true`, because staging has no such Secret. A production pod without the Secret does not start silently in the wrong mode: the mode is `forward`, so the missing `GENERIC_URL` stops the program at startup, and the pod goes into `CrashLoopBackOff`.

## Kubernetes resources

- Deployment `broadcaster-dep` (`base/broadcaster/deployment.yaml` in Kubernetes1-config): 6 replicas of `patrick11211/broadcaster`. The tag of the image is set in the overlays of Kubernetes1-config by the release workflows. Requests 10m CPU and 32Mi memory, limits 100m CPU and 64Mi memory.
- No Service, because the broadcaster does not receive any requests; it only connects out to NATS and the external service.
- No probes, because it has no HTTP endpoint. It reconnects to NATS by itself: it retries every 5 seconds until the first connection succeeds, and then reconnects automatically without a limit on the number of attempts.

`base/broadcaster/kustomization.yaml` makes the directory usable as a base. It is included in the overlays `staging` and `production`, but not in `gke`, because NATS was never installed in GKE.

## Logging

The broadcaster writes logs to stdout in logfmt. Every line contains the name of the pod, so the logs show which replica handled a message. The line `subscribed` also shows the mode.

Events: `subscribed`, `message_logged`, `message_forwarded`, `forward_failed`, `message_invalid`, `message_ignored`, `nats_connect_failed`, `nats_disconnected`, `nats_reconnected` and `nats_error`.

## Deploy to k3d

NATS, the Secrets and the rest of the project are set up as described in the README of Kubernetes1-config. The broadcaster is part of both overlays, so Argo CD deploys it together with the rest of each environment. Check the rollout and the mode:

```bash
kubectl rollout status deployment broadcaster-dep -n staging
kubectl logs deployment/broadcaster-dep -n staging | grep subscribed
kubectl logs deployment/broadcaster-dep -n production | grep subscribed
```

The last two lines should show `mode=log` and `mode=forward`.

## Testing with 6 replicas

Check that all 6 replicas are running and subscribed to the queue group:

```bash
kubectl get pods -n production -l app=broadcaster
kubectl logs -n production -l app=broadcaster --prefix | grep subscribed
```

Publish 10 events directly to NATS with the `nats-box` pod of the NATS Helm chart:

```bash
kubectl exec -n production deployment/nats-box -- nats pub todos '{"event": "created", "todo": {"id": 0, "content": "test {{Count}}", "done": false}}' --count 10 -s nats://nats:4222
```

The external service received exactly 10 requests, from `test 1` to `test 10`, each once. The logs show 10 forwarded messages, spread over different replicas:

```bash
kubectl logs -n production -l app=broadcaster --prefix | grep message_forwarded
kubectl logs -n production -l app=broadcaster | grep -c message_forwarded
```

Creating a todo in the todo app and marking it as done sends two messages: one for `created` and one for `done`.

In staging, the same events appear only in the log, and the external service receives nothing:

```bash
kubectl logs -n staging -l app=broadcaster --prefix | grep message_logged
```

## Build the image

The images deployed to k3d are built by the release workflows `.github/workflows/project-staging.yaml` and `.github/workflows/project-production.yaml`; see the section Release workflows in `../todo_app/README.md`. To build the image locally for testing:

```bash
docker build -t patrick11211/broadcaster:local .
```

## Run locally

Start Postgres, NATS and the todo backend as described in `../todo_backend/README.md`, then run the broadcaster in one of the two modes:

```bash
pip install -r requirements.txt
NATS_URL=nats://localhost:4222 NATS_SUBJECT=todos NATS_QUEUE=broadcaster \
  BROADCASTER_MODE=forward GENERIC_URL=<url-of-the-chat-service> python main.py
```

```bash
NATS_URL=nats://localhost:4222 NATS_SUBJECT=todos NATS_QUEUE=broadcaster \
  BROADCASTER_MODE=log python main.py
```

Creating a todo in the backend then sends a message to `GENERIC_URL`, or writes it to the log:

```bash
curl -X POST --data-urlencode "todo=Buy milk" localhost:3000/todos
```