# Ping-pong

A simple HTTP server with a request counter stored in a Postgres database.
The count is kept when the application or the database restarts.

The application and the database run in the namespace `exercises` in a local k3d cluster, exposed with the Gateway API through Envoy Gateway.
The version for Google Kubernetes Engine (GKE) is tagged `3.4`.

## Endpoints

- `/`: responds with `pong N` and increases the counter. Exposed through the Gateway as `/pingpong`.
- `/pings`: responds with the current counter value without increasing it. Used by the Log output application inside the cluster.
- `/healthz`: responds with `ok` and status 200. It does not touch the database.
- `/ready`: responds with status 200 when the application can connect to the database (it runs `SELECT 1`), and with status 503 otherwise. Used by the readiness probe.

If the database is not reachable, `/` and `/pings` respond with status 503.
`/healthz` and `/ready` are not written to the log, because they are called every few seconds.

## Readiness probe

The deployment (`manifests/deployment.yaml`) has a readiness probe that requests `/ready` on port 3000 every 5 seconds, starting 5 seconds after the container starts, with a timeout of 3 seconds.

While the database is not available, the pod is not ready (`0/1`): the Service `ping-pong-svc` does not send traffic to it, and a rolling update does not replace ready pods with it. When the database becomes available, the pod becomes ready (`1/1`) automatically.

To see this, apply everything except the database StatefulSet, check the pods, and then add the database:

```bash
kubectl get po -n exercises
kubectl apply -f manifests/postgres-statefulset.yaml
kubectl get po -n exercises --watch
```

## Database

Postgres runs as a StatefulSet (`manifests/postgres-statefulset.yaml`) with one replica and a headless Service `postgres-svc` (`manifests/postgres-service.yaml`).
Its data is stored in a PersistentVolumeClaim created from `volumeClaimTemplates`. No `storageClassName` is set, so the default StorageClass of the cluster is used (`local-path` in k3d).

The counter is stored in the table `pingpong`, which is created automatically on the first request.

## Gateway API and route rewriting

`ping-pong-svc` is a `ClusterIP` Service on port 2346 (target port 3000).
The HTTPRoute `ping-pong-route` (`manifests/httproute.yaml`) is attached to the Gateway `exercises-gateway` defined in `../log_output/manifests/gateway.yaml`.

The route matches the path prefix `/pingpong` and uses a `URLRewrite` filter to replace the prefix with `/` before the request is sent to the application:

```
GET http://localhost:8081/pingpong  →  Gateway rewrites the path  →  GET / in the ping-pong pod
```

## Configuration

- `PORT`: HTTP port (default: 3000)
- `PGHOST`, `PGUSER`, `PGDATABASE`, `PGPASSWORD`: database connection, read by psycopg

The database password is stored in the Secret `postgres-secret`, which is not included in the repository.
Postgres reads it as `POSTGRES_PASSWORD`, and the Ping-pong deployment passes the same value as `PGPASSWORD`.

## Run locally

```bash
docker run --rm -d --name pingpong-db -e POSTGRES_PASSWORD=secret -p 5432:5432 postgres:16
pip install -r requirements.txt
PGHOST=localhost PGUSER=postgres PGDATABASE=postgres PGPASSWORD=secret python main.py
```

In another terminal:

```bash
curl localhost:3000/ready
curl localhost:3000/
curl localhost:3000/pings
```

Stop the database afterwards:

```bash
docker stop pingpong-db
```

## Build and push the image

```bash
docker build -t patrick11211/ping-pong:4.1 .
docker push patrick11211/ping-pong:4.1
```

## Deploy to k3d

The cluster is created without Traefik, and Envoy Gateway handles the Gateway API. See `../log_output/README.md` for creating the cluster and installing Envoy Gateway.

Create the namespace and the Secret, then deploy Ping-pong and Log output (which contains the Gateway):

```bash
kubectl apply -f ../namespaces/exercises.yaml
kubectl create secret generic postgres-secret -n exercises --from-literal=POSTGRES_PASSWORD=<your-password>
kubectl apply -f manifests/ -f ../log_output/manifests/
```

Then open `http://localhost:8081/pingpong`.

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