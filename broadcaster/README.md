# Broadcaster

The broadcaster forwards the events of the todos from NATS to an external chat service. When a todo is created or marked as done, the todo backend publishes an event to NATS, and the broadcaster sends a message about it to the URL `GENERIC_URL`.

It runs in the namespace `project` of the local k3d cluster, with 6 replicas.

## How it works

```text
todo backend → NATS subject "todos" → queue group "broadcaster" picks one of the 6 replicas → event formatted as a message → POST to GENERIC_URL
```

The backend publishes events like these (see `../todo_backend/README.md`):

```json
{"event": "created", "todo": {"id": 3, "content": "Buy milk", "done": false}}
{"event": "done", "todo": {"id": 3, "content": "Buy milk", "done": true}}
```

The broadcaster turns each event into a sentence and sends it with the "Generic" format:

| Event | Message |
|---|---|
| `created` | `A todo was created: <content>` |
| `done` | `A todo was marked as done: <content>` |

```json
{"user": "bot", "message": "A todo was created: Buy milk"}
```

Messages that are not valid JSON, or have an unknown event, are logged and skipped.

The whole program uses `asyncio`, like the NATS client `nats-py`. The HTTP request to the external service uses `urllib`, which blocks, so it runs in a worker thread with `asyncio.to_thread`, and the event loop keeps serving the NATS connection in the meantime.

## Scaling without duplicates

With a normal subscription, every subscriber receives every message. With 6 replicas, each event would then be forwarded 6 times.

All replicas therefore subscribe to the subject `NATS_SUBJECT` (`todos`) as members of the same queue group `NATS_QUEUE` (`broadcaster`). NATS delivers each message to only one member of a queue group, chosen at random, so each event is forwarded once, no matter how many replicas are running.

## Delivery guarantees

Messages may be lost, but they are never sent twice:

- Core NATS delivers a message at most once, only to subscribers that are connected when it is published. An event published while no broadcaster is connected, for example during a restart, is lost.
- If the request to the external service fails, it is logged as `forward_failed` and not retried. A failed request may still have reached the service, for example when only the response was lost, so a retry could create a duplicate.

A missing notification is acceptable, but a duplicate is not. Delivering every message exactly once would need the persistence, acknowledgements and deduplication of NATS JetStream.

## Configuration

The ConfigMap `broadcaster-config` (`manifests/configmap.yaml`) and the Secret `broadcaster-secret` are passed to the container with `envFrom`:

| Variable | Source | Value |
|---|---|---|
| `NATS_URL` | ConfigMap | `nats://nats:4222`, the Service created by the NATS Helm chart |
| `NATS_SUBJECT` | ConfigMap | `todos`, the same subject that the backend publishes to |
| `NATS_QUEUE` | ConfigMap | `broadcaster`, the queue group shared by all replicas |
| `GENERIC_URL` | Secret | the URL of the external service |

All variables are required. The program stops at startup if one is missing.

`GENERIC_URL` is kept in a Secret, which is not included in the repository, because anyone who knows a webhook URL can post messages to it. It was tested with a URL from [webhook.site](https://webhook.site), which lists every request it receives.

```bash
kubectl create secret generic broadcaster-secret -n project --from-literal=GENERIC_URL=<url-of-the-chat-service>
```

## Kubernetes resources

- Deployment `broadcaster-dep` (`manifests/deployment.yaml`): 6 replicas of `patrick11211/broadcaster`. The tag of the image is set in `../overlays/k3d`. Requests 10m CPU and 32Mi memory, limits 100m CPU and 64Mi memory.
- No Service, because the broadcaster does not receive any requests; it only connects out to NATS and the external service.
- No probes, because it has no HTTP endpoint. It reconnects to NATS by itself: it retries every 5 seconds until the first connection succeeds, and then reconnects automatically without a limit on the number of attempts.

`manifests/kustomization.yaml` makes the directory usable as a base. It is included only in `../overlays/k3d`: NATS is not installed in GKE, and the GKE workflow does not build the broadcaster image.

## Logging

The broadcaster writes logs to stdout in logfmt. Every line contains the name of the pod, so the logs show which replica handled a message.

Events: `subscribed`, `message_forwarded`, `forward_failed`, `message_invalid`, `message_ignored`, `nats_connect_failed`, `nats_disconnected`, `nats_reconnected` and `nats_error`.

## Deploy to k3d

NATS, the Secret and the rest of the project are set up as described in `../todo_app/README.md`. The broadcaster is part of `overlays/k3d`, so Argo CD deploys it together with the rest of the project. Check the rollout with:

```bash
kubectl rollout status deployment broadcaster-dep -n project
```

## Testing with 6 replicas

Check that all 6 replicas are running and subscribed to the queue group:

```bash
kubectl get pods -n project -l app=broadcaster
kubectl logs -n project -l app=broadcaster --prefix | grep subscribed
```

Publish 10 events directly to NATS with the `nats-box` pod of the NATS Helm chart:

```bash
kubectl exec -n project deployment/nats-box -- nats pub todos '{"event": "created", "todo": {"id": 0, "content": "test {{Count}}", "done": false}}' --count 10 -s nats://nats:4222
```

The external service received exactly 10 requests, from `test 1` to `test 10`, each once. The logs show 10 forwarded messages, spread over different replicas:

```bash
kubectl logs -n project -l app=broadcaster --prefix | grep message_forwarded
kubectl logs -n project -l app=broadcaster | grep -c message_forwarded
```

Creating a todo in the todo app and marking it as done sends two messages: one for `created` and one for `done`.

## Build the image

The image deployed to k3d is built by the release workflow `.github/workflows/project.yaml`; see the GitOps section in `../todo_app/README.md`. To build it locally for testing:

```bash
docker build -t patrick11211/broadcaster:local .
```

## Run locally

Start Postgres, NATS and the todo backend as described in `../todo_backend/README.md`, then:

```bash
pip install -r requirements.txt
NATS_URL=nats://localhost:4222 NATS_SUBJECT=todos NATS_QUEUE=broadcaster \
  GENERIC_URL=<url-of-the-chat-service> python main.py
```

Creating a todo in the backend then sends a message to `GENERIC_URL`:

```bash
curl -X POST --data-urlencode "todo=Buy milk" localhost:3000/todos
```