# Ping-pong

A simple HTTP server with a request counter stored in a Postgres database.
The count is kept when the application or the database restarts.

The application and the database run in the namespace `exercises`.

## Endpoints

- `/pingpong`: responds with `pong N` and increases the counter. Exposed to browsers through the Ingress.
- `/pings`: responds with the current counter value without increasing it. Used by the Log output application inside the cluster; not exposed through the Ingress.

If the database is not reachable, both endpoints respond with status 503.

## Database

Postgres runs as a StatefulSet (`manifests/postgres-statefulset.yaml`) with one replica and a headless Service `postgres-svc` (`manifests/postgres-service.yaml`).
Its data is stored in a PersistentVolumeClaim created from `volumeClaimTemplates` with the `local-path` storage class.

The counter is stored in the table `pingpong`, which is created automatically on the first request.

## Configuration

- `PORT`: HTTP port (default: 3000)
- `PGHOST`, `PGUSER`, `PGDATABASE`, `PGPASSWORD`: database connection, read by psycopg

The database password is stored in the Secret `postgres-secret`, which is not included in the repository.
Postgres reads it as `POSTGRES_PASSWORD`, and the Ping-pong deployment passes the same value as `PGPASSWORD`.

## Run locally

Start a Postgres container:

```bash
docker run --rm -d --name pingpong-db -e POSTGRES_PASSWORD=secret -p 5432:5432 postgres:16
```

Then start the application:

```bash
pip install -r requirements.txt
PGHOST=localhost PGUSER=postgres PGDATABASE=postgres PGPASSWORD=secret python main.py
```

In another terminal:

```bash
curl localhost:3000/pingpong
curl localhost:3000/pings
```

Stop the database afterwards:

```bash
docker stop pingpong-db
```

## Build and push the image

```bash
docker build -t patrick11211/ping-pong:2.7 .
docker push patrick11211/ping-pong:2.7
```

## Deploy to Kubernetes

Create the namespace and the Secret with a password of your choice:

```bash
kubectl apply -f ../namespaces/
kubectl create secret generic postgres-secret -n exercises --from-literal=POSTGRES_PASSWORD=<your-password>
```

Deploy the database, the application and the shared Ingress:

```bash
kubectl apply -f manifests/
kubectl apply -f ../log_output/manifests/
```

Check the status and logs:

```bash
kubectl get pods,pvc -n exercises
kubectl logs deployment/ping-pong-dep -n exercises
```

## Inspect the database

```bash
kubectl run -it --rm --restart=Never --image postgres:16 psql-for-debugging -n exercises -- sh
```

Inside the pod:

```bash
psql postgres://postgres:<your-password>@postgres-svc:5432/postgres
```

```sql
SELECT * FROM pingpong;
```

## Access

Open http://localhost:8081/pingpong in a browser. The number increases on every request.