# Todo backend

The backend of the project. It stores the todos in a Postgres database and serves them as JSON.

The backend and the database run in Google Kubernetes Engine (GKE). The branch `main` is deployed to the namespace `project`. The project is deployed with Kustomize and GitHub Actions; see `../todo_app/README.md`.

## Endpoints

- `GET /todos`: responds with all todos as JSON. Used by the todo app inside the cluster.
- `POST /todos`: creates a todo from the form field `todo` and redirects to `REDIRECT_URL` with status 303. Exposed through the Gateway, because the form in the browser posts here.
  A todo must be 1–140 characters long; otherwise it is rejected with status 400.
- `/healthz`: responds with `ok` and status 200. Used as the health check of the GKE load balancer. It does not touch the database and is not logged.

## Logging

The backend writes logs to stdout in logfmt, for example:

```
level=info event=todo_created id=5
level=warning event=todo_rejected reason=too_long length=180
```

Events: `todo_received`, `todo_rejected` (`reason=empty` or `reason=too_long`), `todo_created`, `database_error` and `http_request`.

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

Postgres runs as a StatefulSet (`manifests/postgres-statefulset.yaml`) with a headless Service `postgres-svc` (`manifests/postgres-service.yaml`).
Its data is stored in a PersistentVolumeClaim created from `volumeClaimTemplates`. No `storageClassName` is set, so the default StorageClass of the cluster is used.

The volume is mounted at `/var/lib/postgresql/data`, but the data directory is set to the subdirectory `/var/lib/postgresql/data/pgdata` with the environment variable `PGDATA`.
A new GKE persistent disk contains a `lost+found` directory, and Postgres refuses to initialize a data directory that is not empty.

The todos are stored in the table `todos (id SERIAL, content TEXT, created_at TIMESTAMPTZ)`. All queries are parameterized.

## Backups

The CronJob `todo-backup-cronjob` (`manifests/backup-cronjob.yaml`) backs up the database once every 24 hours (at 00:00 UTC) and uploads the backup to the Google Cloud Storage bucket `patrick11211-todo-backups`. It is deployed only for the branch `main`.

Each run is a pod with two steps that share an `emptyDir` volume:

1. The init container `dump` (`postgres:16`) runs `pg_dump` and writes the backup to `/backup/backup.sql`. It reads the connection settings from the ConfigMap `todo-backend-config` and the password from the Secret `postgres-secret`.
2. The container `upload` (`google/cloud-sdk:slim`) starts only after the dump has succeeded. It authenticates as a service account and uploads the file as `backup-<date>-<time>.sql`.

The time is part of the file name, so every run creates a new object. Overwriting an existing object would also require permission to delete objects.

### Access to Cloud Storage

The upload uses the Google Cloud service account `todo-backup-sa`. It has the roles `roles/storage.objectCreator` and `roles/storage.objectViewer` on the backup bucket only, not on the whole project.

Its JSON key is stored in the Kubernetes Secret `storage-sa-key` and mounted as the file `/var/secrets/google/key.json`. The key is never stored in the repository; `key.json` is listed in `.gitignore`.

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

A newly created service account can take a minute to become visible to Cloud Storage. If a binding fails with "does not exist", wait and run it again.

A safer alternative is Workload Identity, which lets the pod authenticate without a stored key.

### Run a backup manually

```bash
kubectl create job todo-backup-manual --from=cronjob/todo-backup-cronjob -n project
kubectl logs job/todo-backup-manual -n project -c dump
kubectl logs job/todo-backup-manual -n project -c upload
gcloud storage ls gs://patrick11211-todo-backups
```

The backups can also be downloaded in the Google Cloud console under Cloud Storage → Buckets.

### Restore a backup

```bash
gcloud storage cp gs://patrick11211-todo-backups/<backup-file> backup.sql
kubectl cp backup.sql project/postgres-stset-0:/tmp/backup.sql
kubectl exec -it postgres-stset-0 -n project -- psql -U postgres -d postgres -f /tmp/backup.sql
```

The backup contains `CREATE TABLE` statements, so it should be restored into an empty database. It starts with the psql meta-command `\restrict`, so it must be restored with psql 16.10 or later.

## Configuration

The ConfigMap `todo-backend-config` (`manifests/configmap.yaml`) is passed to the container with `envFrom`:

- `PORT`: HTTP port (3000)
- `TODO_MAX_LENGTH`: maximum length of a todo (140)
- `REDIRECT_URL`: where the browser is redirected after a POST (`/`)
- `PGHOST`, `PGUSER`, `PGDATABASE`: database connection

`PGPASSWORD` is read from the Secret `postgres-secret`, which is created by the deployment workflow in every environment and is not included in the repository.
Postgres reads the same value as `POSTGRES_PASSWORD`.

## Resources

The requests and limits of the backend, Postgres and the backup containers are listed in `../todo_app/README.md`.

## Gateway API

`todo-backend-svc` is a `ClusterIP` Service on port 2345 (target port 3000).

- The HTTPRoute `todo-backend-route` (`manifests/httproute.yaml`) routes `/todos` to it and is attached to the Gateway `project-gateway` defined in `../todo_app/manifests/gateway.yaml`.
- The HealthCheckPolicy `todo-backend-healthcheck` (`manifests/healthcheckpolicy.yaml`) moves the load balancer health check to `/healthz` on port 3000. Without it, the health check would request `/`, which the backend does not serve, and the load balancer would not send traffic to the backend.

These manifests target GKE. To run the project in a local k3d cluster with Ingress, use the version tagged `2.10`.

## Build and push the image manually

The image is built and deployed automatically by GitHub Actions. To build it by hand:

```bash
docker build -t patrick11211/todo-backend:<tag> .
docker push patrick11211/todo-backend:<tag>
```

## Run locally

```bash
docker run --rm -d --name todo-db -e POSTGRES_PASSWORD=secret -p 5432:5432 postgres:16
pip install -r requirements.txt
PORT=3000 TODO_MAX_LENGTH=140 REDIRECT_URL=http://localhost:8080/ \
  PGHOST=localhost PGUSER=postgres PGDATABASE=postgres PGPASSWORD=secret python main.py
```

```bash
curl localhost:3000/healthz
curl -X POST --data-urlencode "todo=Buy milk" localhost:3000/todos
curl localhost:3000/todos
```

Stop the database afterwards:

```bash
docker stop todo-db
```

## Inspect the database

```bash
kubectl run -it --rm --restart=Never --image postgres:16 psql-for-debugging -n project -- sh
```

Inside the pod:

```bash
psql postgres://postgres:<your-password>@postgres-svc:5432/postgres
```

```sql
SELECT * FROM todos;
```