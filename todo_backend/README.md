# Todo backend

The backend of the project. It stores the todos in a Postgres database and serves them as JSON.

The backend and the database run in the namespace `project` in Google Kubernetes Engine (GKE). The project is deployed with Kustomize; see `../todo_app/README.md`.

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

## Database

Postgres runs as a StatefulSet (`manifests/postgres-statefulset.yaml`) with a headless Service `postgres-svc` (`manifests/postgres-service.yaml`).
Its data is stored in a PersistentVolumeClaim created from `volumeClaimTemplates`. No `storageClassName` is set, so the default StorageClass of the cluster is used.

The volume is mounted at `/var/lib/postgresql/data`, but the data directory is set to the subdirectory `/var/lib/postgresql/data/pgdata` with the environment variable `PGDATA`.
A new GKE persistent disk contains a `lost+found` directory, and Postgres refuses to initialize a data directory that is not empty.

The todos are stored in the table `todos (id SERIAL, content TEXT, created_at TIMESTAMPTZ)`. All queries are parameterized.

## Configuration

The ConfigMap `todo-backend-config` (`manifests/configmap.yaml`) is passed to the container with `envFrom`:

- `PORT`: HTTP port (3000)
- `TODO_MAX_LENGTH`: maximum length of a todo (140)
- `REDIRECT_URL`: where the browser is redirected after a POST (`/`)
- `PGHOST`, `PGUSER`, `PGDATABASE`: database connection

`PGPASSWORD` is read from the Secret `postgres-secret`, which is not included in the repository.
Postgres reads the same value as `POSTGRES_PASSWORD`.

## Gateway API

`todo-backend-svc` is a `ClusterIP` Service on port 2345 (target port 3000).

- The HTTPRoute `todo-backend-route` (`manifests/httproute.yaml`) routes `/todos` to it and is attached to the Gateway `project-gateway` defined in `../todo_app/manifests/gateway.yaml`.
- The HealthCheckPolicy `todo-backend-healthcheck` (`manifests/healthcheckpolicy.yaml`) moves the load balancer health check to `/healthz` on port 3000. Without it, the health check would request `/`, which the backend does not serve, and the load balancer would not send traffic to the backend.

These manifests target GKE. To run the project in a local k3d cluster with Ingress, use the version tagged `2.10`.

## Build and push the image

```bash
docker build -t patrick11211/todo-backend:3.5 .
docker push patrick11211/todo-backend:3.5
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