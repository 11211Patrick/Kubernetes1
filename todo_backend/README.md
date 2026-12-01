# Todo backend

A service that stores todo items in a Postgres database.
The todos are kept when the service or the database restarts.

The service and the database run in the namespace `project`.

## Endpoints

- `GET /todos`: returns the list of todos as JSON, for example `["Learn Kubernetes"]`.
- `POST /todos`: creates a new todo from a form field `todo`, then redirects the browser to `REDIRECT_URL` with status 303.
  Requests with an empty todo or a todo longer than `TODO_MAX_LENGTH` are rejected with status 400.

If the database is not reachable, both endpoints respond with status 503.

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

In another terminal:

```bash
curl -i -X POST -d "todo=Learn Kubernetes" localhost:3000/todos
curl localhost:3000/todos
```

Stop the database afterwards:

```bash
docker stop todo-db
```

## Build and push the image

```bash
docker build -t patrick11211/todo-backend:2.8 .
docker push patrick11211/todo-backend:2.8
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

Check the status, logs and configuration:

```bash
kubectl get pods,pvc -n project
kubectl logs deployment/todo-backend-dep -n project
kubectl exec deployment/todo-backend-dep -n project -- printenv PORT PGHOST PGUSER PGDATABASE
```

After changing the ConfigMap, restart the pod to apply the new values:

```bash
kubectl rollout restart deployment/todo-backend-dep -n project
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