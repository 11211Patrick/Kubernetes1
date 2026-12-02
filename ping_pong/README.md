# Ping-pong

A simple HTTP server with a request counter stored in a Postgres database.
The count is kept when the application or the database restarts.

The application and the database run in the namespace `exercises` in Google Kubernetes Engine (GKE).

## Endpoints

The application serves its main behavior in the root path and does not know the URL it is exposed at outside the cluster.

- `/`: responds with `pong N` and increases the counter.
- `/pings`: responds with the current counter value without increasing it. Used by the Log output application inside the cluster through the Service `ping-pong-svc`; not exposed through the Gateway.
- `/healthz`: responds with `ok` and status 200. Used as the health check of the GKE load balancer. It does not touch the database or the counter.

If the database is not reachable, `/` and `/pings` respond with status 503.

## Gateway API and route rewriting

`ping-pong-svc` is a `ClusterIP` Service on port 2346 (target port 3000).
The HTTPRoute `ping-pong-route` (`manifests/httproute.yaml`) is attached to the Gateway `exercises-gateway` defined in `../log_output/manifests/gateway.yaml`.

The route matches the path prefix `/pingpong` and uses a `URLRewrite` filter to replace the prefix with `/` before the request is sent to the application:

```
GET http://<ADDRESS>/pingpong  →  Gateway rewrites the path  →  GET / in the ping-pong pod
```

The URL structure of the cluster is defined only in the HTTPRoute. To expose the application at another path, only the route needs to be changed, not the application.

## Health check

By default, the GKE load balancer health check requests the path `/`.
Because `/` now increases the counter, the health check is moved to `/healthz` with a GKE `HealthCheckPolicy` (`manifests/healthcheckpolicy.yaml`), which targets `ping-pong-svc` and checks port 3000 of the pods.
Without it, every health check would increase the counter.

The HealthCheckPolicy is specific to GKE.

## Database

Postgres runs as a StatefulSet (`manifests/postgres-statefulset.yaml`) with one replica and a headless Service `postgres-svc` (`manifests/postgres-service.yaml`).
Its data is stored in a PersistentVolumeClaim created from `volumeClaimTemplates`.
No `storageClassName` is set, so the default StorageClass of the cluster is used.

The counter is stored in the table `pingpong`, which is created automatically on the first request.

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
curl localhost:3000/
curl localhost:3000/pings
curl localhost:3000/healthz
```

Stop the database afterwards:

```bash
docker stop pingpong-db
```

## Build and push the image

```bash
docker build -t patrick11211/ping-pong:3.4 .
docker push patrick11211/ping-pong:3.4
```

## Deploy to GKE

These manifests target GKE. To run the application in a local k3d cluster with Ingress, use the version tagged `3.2`.

Create a GKE cluster (see the course material) with the Gateway API enabled, then connect kubectl to it:

```bash
gcloud container clusters get-credentials <cluster-name> --zone=<zone>
gcloud container clusters update <cluster-name> --gateway-api=standard --zone=<zone>
kubectl config current-context
kubectl get gatewayclass
```

Create the namespace and the Secret, then deploy Ping-pong and Log output (which contains the Gateway):

```bash
kubectl apply -f ../namespaces/
kubectl create secret generic postgres-secret -n exercises --from-literal=POSTGRES_PASSWORD=<your-password>
kubectl apply -f manifests/ -f ../log_output/manifests/
```

Check the route, the health check policy and the health check created in Google Cloud:

```bash
kubectl get gateway -n exercises --watch
kubectl describe httproute ping-pong-route -n exercises
kubectl describe healthcheckpolicy ping-pong-healthcheck -n exercises
gcloud compute health-checks list --format="table(name,httpHealthCheck.port,httpHealthCheck.requestPath)"
```

Then open `http://<ADDRESS>/pingpong`. Two consecutive requests should return numbers that differ by exactly one.

### Clean up

Delete the resources and the claim before deleting the cluster, so that the load balancer and the persistent disk are removed as well:

```bash
kubectl delete -f ../log_output/manifests/ -f manifests/
kubectl delete pvc --all -n exercises
gcloud container clusters delete <cluster-name> --zone=<zone>
gcloud compute disks list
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