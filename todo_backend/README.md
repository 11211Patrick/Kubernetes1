# Todo backend

A service that stores todo items in a Postgres database.
The todos are kept when the service or the database restarts.

The service and the database run in the namespace `project`.

## Endpoints

- `GET /todos`: returns the list of todos as JSON, for example `["Learn Kubernetes"]`.
- `POST /todos`: creates a new todo from a form field `todo`, then redirects the browser to `REDIRECT_URL` with status 303.
  Requests with an empty todo or a todo longer than `TODO_MAX_LENGTH` (140) are rejected with status 400.

If the database is not reachable, both endpoints respond with status 503.

## Logging

Every todo sent to the backend is logged to stdout in logfmt format (`key=value`), so it can be collected by Alloy and searched in Grafana through Loki.

| Event | Level | When |
|---|---|---|
| `event=todo_received` | INFO | Every todo sent to `POST /todos` |
| `event=todo_rejected reason=empty` | WARNING | The todo is empty |
| `event=todo_rejected reason=too_long` | WARNING | The todo is longer than `TODO_MAX_LENGTH` |
| `event=todo_created` | INFO | The todo was saved, with its database `id` |
| `event=database_error` | ERROR | The database could not be reached |
| `event=http_request` | INFO | Every HTTP request |

Long todos are shortened to 50 characters in the logs.

Example:

```
2026-12-02 03:30:00,123 level=WARNING event=todo_rejected reason=too_long length=141 max=140 todo="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa..."
```

### Search in Grafana

In Grafana, open Explore, select the Loki data source and use:

```
{namespace="project"} |= "event=todo_"
```

Only rejected todos:

```
{namespace="project"} | logfmt | event="todo_rejected"
```

![Rejected todos in Grafana](grafana-rejected-todos.png)

## Database

Postgres runs as a StatefulSet (`manifests/postgres-statefulset.yaml`) with one replica and a headless Service `postgres-svc` (`manifests/postgres-service.yaml`).
Its data is stored in a PersistentVolumeClaim created from `volumeClaimTemplates` with the `local-path` storage class.

The todos are stored in the table `todos` (`id`, `content`, `created_at`), which is created automatically on the first request.

## Configuration

All configuration is passed as environment variables. There are no default values in the source code;
the service exits with an error message if a variable is missing.

| Variable | Description | Source in the cluster |
|---|---|---|
| `PORT` | HTTP port | ConfigMap `todo-backend-config`: `3000` |
| `TODO_MAX_LENGTH` | Maximum length of a todo | ConfigMap: `140` |
| `REDIRECT_URL` | Where the browser is redirected after creating a todo | ConfigMap: `/` |
| `PGHOST` | Database host | ConfigMap: `postgres-svc` |
| `PGUSER` | Database user | ConfigMap: `postgres` |
| `PGDATABASE` | Database name | ConfigMap: `postgres` |
| `PGPASSWORD` | Database password | Secret `postgres-secret`, key `POSTGRES_PASSWORD` |

The Secret is not included in the repository.
Postgres reads it as `POSTGRES_PASSWORD`, and the todo-backend deployment passes the same value as `PGPASSWORD`.
`PORT` must match the `targetPort` of the Service.

## Run locally

Start a Postgres container:

```bash
docker run --rm -d --name todo-db -e POSTGRES_PASSWORD=secret -p 5432:5432 postgres:16
```

Then start the service:

```bash
pip install -r requirements.txt
PORT=3000 TODO_MAX_LENGTH=140 REDIRECT_URL=/ \
PGHOST=localhost PGUSER=postgres PGDATABASE=postgres PGPASSWORD=secret \
python main.py
```

Stop the database afterwards:

```bash
docker stop todo-db
```

## Build and push the image

```bash
docker build -t patrick11211/todo-backend:2.10 .
docker push patrick11211/todo-backend:2.10
```

## Deploy to Kubernetes

Create the namespace and the Secret with a password of your choice:

```bash
kubectl apply -f ../namespaces/
kubectl create secret generic postgres-secret -n project --from-literal=POSTGRES_PASSWORD=<your-password>
```

Deploy the database and the service:

```bash
kubectl apply -f manifests/
```

The Service `todo-backend-svc` exposes the service inside the namespace on port 2345.
The path `/todos` is routed to this service by the Ingress defined in `../todo_app/manifests/ingress.yaml`.

Check the status and logs:

```bash
kubectl get pods,pvc -n project
kubectl logs deployment/todo-backend-dep -n project
```

## Test the length limit

A valid todo is created (status 303):

```bash
curl -i -X POST --data-urlencode "todo=Learn logging" localhost:8081/todos
```

A todo with 141 characters is rejected (status 400):

```bash
curl -i -X POST --data-urlencode "todo=$(printf 'a%.0s' {1..141})" localhost:8081/todos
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

## Access

```bash
curl localhost:8081/todos
```