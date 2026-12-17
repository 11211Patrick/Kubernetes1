# Todo backend

The backend of the project. It stores the todos in a Postgres database, serves them as JSON and marks them as done. When a todo is created or marked as done, it publishes an event to NATS, which the broadcaster forwards to a chat service.

The backend and the database run in the namespaces `staging` and `production` of a local k3d cluster; see `../todo_app/README.md`. Each environment has its own database. The Kubernetes manifests are in the repository [Kubernetes1-config](https://github.com/11211Patrick/Kubernetes1-config), in the directory `base/todo-backend`.

## Endpoints

- `GET /todos`: responds with all todos as JSON, for example `[{"id": 1, "content": "Buy milk", "done": false}]`. Used by the todo app inside the cluster.
- `POST /todos`: creates a todo from the form field `todo` and redirects to `REDIRECT_URL` with status 303. Exposed through the Gateway, because the form in the browser posts here.
  A todo must be 1–140 characters long; otherwise it is rejected with status 400.
- `PUT /todos/<id>`: marks the todo as done and responds with the updated todo as JSON, for example `{"id": 1, "content": "Buy milk", "done": true}`. Exposed through the Gateway, because the "Mark done" button in the browser sends it.
  If no todo has the id, or the id is not a number, it responds with status 404.
- `/healthz`: responds with `ok` and status 200. It does not touch the database. Used by the liveness probe and by the GKE load balancer health check.
- `/ready`: responds with status 200 when the backend can connect to the database (it runs `SELECT 1`), and with status 503 otherwise. Used by the readiness probe and by the todo app's own `/ready`.

`/healthz` and `/ready` are not logged.

## Marking a todo as done

Each todo has a `done` field, which is `false` when the todo is created. `PUT /todos/<id>` sets it to `true`:

```bash
curl -X PUT localhost:3000/todos/1
```

```json
{"id": 1, "content": "Buy milk", "done": true}
```

PUT is used, because the request sets the todo to a known state: sending the same request again gives the same result. Marking a todo that is already done responds with status 200 and changes nothing. The request body is not used.

The id must be a number that fits in the `id` column. Any other path under `/todos/` responds with status 404, and so does an id that no todo has.

## Events in NATS

When a todo is created (`POST /todos`) or marked as done (`PUT /todos/<id>`), the backend publishes a message to the NATS subject `NATS_SUBJECT` (`todos`):

```json
{"event": "created", "todo": {"id": 3, "content": "Buy milk", "done": false}}
{"event": "done", "todo": {"id": 3, "content": "Buy milk", "done": true}}
```

The message is published only after the change has been saved in the database. The broadcaster (`../broadcaster`) subscribes to the subject and forwards the events to a chat service.

The NATS client (`nats-py`) is based on `asyncio`, but the HTTP server of the backend is not. The NATS connection therefore runs in a background thread with its own event loop, and the request handlers hand each message over to that thread, waiting at most 2 seconds. The connection is opened when the backend starts and is kept open:

- If NATS cannot be reached at startup, the backend retries every 5 seconds.
- If the connection is lost later, the client reconnects automatically, without a limit on the number of attempts.

Events are delivered at most once. If NATS is not connected, or publishing fails, the backend logs `nats_publish_skipped` or `nats_publish_failed`, and the request still succeeds: the todo is saved, but the event is lost. Missing a notification is acceptable, and the request never fails because of NATS.

To watch the events, subscribe with the `nats-box` pod that the NATS Helm chart installs (use `-n production` for production):

```bash
kubectl exec -n staging -it deployment/nats-box -- nats sub todos -s nats://nats:4222
```

NATS is installed with Helm in both namespaces in k3d (see the README of Kubernetes1-config). It was not installed in GKE, so there the backend only logged connection failures, and no events were sent.

## Probes

The deployment (`base/todo-backend/deployment.yaml` in Kubernetes1-config) has two probes on port 3000:

- **Readiness**, `/ready`, every 5 seconds: while the database is not available, the pod is not ready and the Service sends no traffic to it. The container is not restarted, because restarting the backend cannot fix the database.
- **Liveness**, `/healthz`, every 5 seconds, 3 failures: restarts the container only if the process itself stops responding. It does not check the database, so a database outage does not cause restarts.

## Logging

The backend writes logs to stdout in logfmt, for example:

```
level=info event=todo_created id=5
level=warning event=todo_rejected reason=too_long length=180
```

Events: `todo_received`, `todo_rejected` (`reason=empty` or `reason=too_long`), `todo_created`, `todo_done`, `todo_not_found`, `database_error` and `http_request`.

Events about NATS: `nats_connected`, `nats_connect_failed`, `nats_disconnected`, `nats_reconnected`, `nats_error`, `todo_published`, `nats_publish_skipped` and `nats_publish_failed`.

In the local k3d cluster with Loki and Grafana (version tagged `2.10`), the rejected todos were found in Grafana; see `grafana-rejected-todos.png`.

### Logs in Google Cloud Logging

In GKE, a logging agent on every node collects the stdout and stderr of the containers and stores them in Cloud Logging, together with Kubernetes metadata such as the cluster, namespace, pod and container name. Workload logging is enabled by default; it can be checked with:

```bash
gcloud container clusters describe <cluster-name> --format="value(loggingConfig.componentConfig.enableComponents)"
```

The output should include `WORKLOADS`.

To find the logs of the backend, open **Logging → Logs Explorer** in the Google Cloud console and run this query:

```
resource.type="k8s_container"
resource.labels.cluster_name="dwk-cluster"
resource.labels.namespace_name="project"
resource.labels.container_name="todo-backend"
```

Adding `textPayload:"todo_"` keeps only the log lines about todos. The same logs are also shown in **Kubernetes Engine → Workloads → todo-backend-dep → Logs**.

The logs when a new todo is created (`todo_received` followed by `todo_created`):

![Logs in Google Cloud Logging when a new todo is created](gke-logs-todo-created.png)

## Database

Postgres runs as a StatefulSet (`base/todo-backend/postgres-statefulset.yaml` in Kubernetes1-config) with a headless Service `postgres-svc` (`base/todo-backend/postgres-service.yaml`).
Its data is stored in a PersistentVolumeClaim created from `volumeClaimTemplates`. No `storageClassName` is set, so the default StorageClass of the cluster is used.

The volume is mounted at `/var/lib/postgresql/data`, but the data directory is set to the subdirectory `/var/lib/postgresql/data/pgdata` with the environment variable `PGDATA`.
A new GKE persistent disk contains a `lost+found` directory, and Postgres refuses to initialize a data directory that is not empty.

The todos are stored in the table `todos (id SERIAL, content TEXT, created_at TIMESTAMPTZ, done BOOLEAN)`. All queries are parameterized.

The column `done` was added in version 4.5. `CREATE TABLE IF NOT EXISTS` does nothing when the table already exists, so the backend also runs this statement when it first connects to the database:

```sql
ALTER TABLE todos ADD COLUMN IF NOT EXISTS done BOOLEAN NOT NULL DEFAULT FALSE
```

An existing table gets the column, and the existing todos get `done = false`. When the column already exists, the statement does nothing, so it is safe to run on every start.

The format of `GET /todos` changed in the same version, from a list of strings to a list of objects. The todo app of version 4.5 expects the new format, so the backend and the todo app should be updated together. While only one of them has been updated, the page shows "Could not load todos.".

## Backups (production and GKE)

The CronJob `todo-backup-cronjob` (`base/todo-backup/backup-cronjob.yaml` in Kubernetes1-config) is part of the overlays `production` and `gke`. It is not part of `staging`, so the staging database is not backed up. In GKE it was deployed only for the branch `main`. It backs up the database once every 24 hours (at 00:00 UTC) and uploads the backup to the Google Cloud Storage bucket `patrick11211-todo-backups`.

Each run is a pod with two steps that share an `emptyDir` volume:

1. The init container `dump` (`postgres:16`) runs `pg_dump` and writes the backup to `/backup/backup.sql`. It reads the connection settings from the ConfigMap `todo-backend-config` and the password from the Secret `postgres-secret`.
2. The container `upload` (`google/cloud-sdk:slim`) starts only after the dump has succeeded. It authenticates as a service account and uploads the file as `backup-<date>-<time>.sql`.

The time is part of the file name, so every run creates a new object. Overwriting an existing object would also require permission to delete objects.

### Access to Cloud Storage

The upload uses the Google Cloud service account `todo-backup-sa`. It has the roles `roles/storage.objectCreator` and `roles/storage.objectViewer` on the backup bucket only, not on the whole project.

Its JSON key is stored in the Kubernetes Secret `storage-sa-key` in the namespace of the environment (`production` in k3d, `project` in GKE), and mounted as the file `/var/secrets/google/key.json`. The key is never stored in the repository; `key.json` is listed in `.gitignore`.

One-time setup (replace the project ID and the bucket name as needed):

```bash
PROJECT_ID=$(gcloud config get project)
BUCKET=patrick11211-todo-backups
SA=todo-backup-sa@$PROJECT_ID.iam.gserviceaccount.com

gcloud storage buckets create gs://$BUCKET --location=asia-east1 --uniform-bucket-level-access
gcloud iam service-accounts create todo-backup-sa --display-name="Todo backup CronJob"
gcloud storage buckets add-iam-policy-binding gs://$BUCKET --member="serviceAccount:$SA" --role="roles/storage.objectCreator"
gcloud storage buckets add-iam-policy-binding gs://$BUCKET --member="serviceAccount:$SA" --role="roles/storage.objectViewer"

gcloud iam service-accounts keys create /tmp/key.json --iam-account=$SA
kubectl create secret generic storage-sa-key -n project --from-file=key.json=/tmp/key.json --dry-run=client -o yaml | kubectl apply -f -
rm /tmp/key.json
```

For k3d, create another key for the same service account and store it in the namespace `production`:

```bash
gcloud iam service-accounts keys create /tmp/key.json --iam-account=$SA
kubectl create secret generic storage-sa-key -n production --from-file=key.json=/tmp/key.json
rm /tmp/key.json
```

Every key stays valid until it is deleted. List the keys with `gcloud iam service-accounts keys list --iam-account=$SA`, and delete the ones that are no longer used.

A newly created service account can take a minute to become visible to Cloud Storage. If a binding fails with "does not exist", wait and run it again.

A safer alternative is Workload Identity, which lets the pod authenticate without a stored key.

### Run a backup manually

The commands are for production in k3d; in GKE, use `-n project`. The Job is not in the configuration repository, so Argo CD does not manage it; delete it afterwards.

```bash
kubectl create job todo-backup-manual --from=cronjob/todo-backup-cronjob -n production
kubectl logs job/todo-backup-manual -n production -c dump
kubectl logs job/todo-backup-manual -n production -c upload
gcloud storage ls gs://patrick11211-todo-backups
kubectl delete job todo-backup-manual -n production
```

### Restore a backup

```bash
gcloud storage cp gs://patrick11211-todo-backups/<backup-file> backup.sql
kubectl cp backup.sql production/postgres-stset-0:/tmp/backup.sql
kubectl exec -it postgres-stset-0 -n production -- psql -U postgres -d postgres -f /tmp/backup.sql
```

The backup contains `CREATE TABLE` statements, so it should be restored into an empty database. It starts with the psql meta-command `\restrict`, so it must be restored with psql 16.10 or later.

## Configuration

The ConfigMap `todo-backend-config` (`base/todo-backend/configmap.yaml` in Kubernetes1-config) is passed to the container with `envFrom`:

- `PORT`: HTTP port (3000)
- `TODO_MAX_LENGTH`: maximum length of a todo (140)
- `REDIRECT_URL`: where the browser is redirected after a POST (`/`)
- `PGHOST`, `PGUSER`, `PGDATABASE`: database connection
- `NATS_URL`: address of NATS (`nats://nats:4222`, the Service created by the NATS Helm chart)
- `NATS_SUBJECT`: the subject of the events (`todos`)

`PGPASSWORD` is read from the Secret `postgres-secret`, which is not included in the repository. In k3d it is created by hand in both namespaces; in GKE the deployment workflow created it in every environment.
Postgres reads the same value as `POSTGRES_PASSWORD`.

## Resources

The requests and limits of the backend, Postgres and the backup containers are listed in `../todo_app/README.md`.

## Gateway API

`todo-backend-svc` is a `ClusterIP` Service on port 2345 (target port 3000). The HTTPRoute `todo-backend-route` (`base/todo-backend/httproute.yaml` in Kubernetes1-config) routes the path prefix `/todos` to it and is attached to the Gateway `project-gateway`. A path prefix matches whole path segments, so `/todos/1` is routed to the backend too, for every HTTP method.

In GKE, the HealthCheckPolicy `todo-backend-healthcheck` (`overlays/gke/todo-backend-healthcheckpolicy.yaml` in Kubernetes1-config) moves the load balancer health check to `/healthz` on port 3000. Without it, the health check would request `/`, which the backend does not serve.

## Build the image

The images deployed to k3d are built by the release workflows `.github/workflows/project-staging.yaml` and `.github/workflows/project-production.yaml`; see the section Release workflows in `../todo_app/README.md`. To build the image locally for testing:

```bash
docker build -t patrick11211/todo-backend:local .
```

## Run locally

```bash
docker run --rm -d --name todo-db -e POSTGRES_PASSWORD=secret -p 5432:5432 postgres:16
docker run --rm -d --name todo-nats -p 4222:4222 nats
pip install -r requirements.txt
PORT=3000 TODO_MAX_LENGTH=140 REDIRECT_URL=http://localhost:8080/ \
  PGHOST=localhost PGUSER=postgres PGDATABASE=postgres PGPASSWORD=secret \
  NATS_URL=nats://localhost:4222 NATS_SUBJECT=todos python main.py
```

```bash
curl localhost:3000/ready
curl -X POST --data-urlencode "todo=Buy milk" localhost:3000/todos
curl localhost:3000/todos
curl -X PUT localhost:3000/todos/1
curl localhost:3000/todos
```

Stop the database and NATS afterwards:

```bash
docker stop todo-db todo-nats
```

## Inspect the database

```bash
kubectl run -it --rm --restart=Never --image postgres:16 psql-for-debugging -n staging -- sh
```

Inside the pod:

```bash
psql postgres://postgres:<your-password>@postgres-svc:5432/postgres
```

```sql
SELECT * FROM todos;
```