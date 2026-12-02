# Ping-pong

A simple HTTP server with a request counter stored in a Postgres database.
The count is kept when the application or the database restarts.

The application and the database run in the namespace `exercises`.
The same manifests work both in a local k3d cluster and in Google Kubernetes Engine (GKE).

## Endpoints

- `/`: responds with `ok` and status 200. Used as a health check by the GKE Ingress load balancer.
  It does not touch the database or the counter, so health checks neither increase the count nor fail when the database is briefly unavailable.
- `/pingpong`: responds with `pong N` and increases the counter. Exposed through the Ingress.
- `/pings`: responds with the current counter value without increasing it. Used by the Log output application inside the cluster; not exposed through the Ingress.

If the database is not reachable, `/pingpong` and `/pings` respond with status 503.

## Database

Postgres runs as a StatefulSet (`manifests/postgres-statefulset.yaml`) with one replica and a headless Service `postgres-svc` (`manifests/postgres-service.yaml`).
Its data is stored in a PersistentVolumeClaim created from `volumeClaimTemplates`.
No `storageClassName` is set, so the default StorageClass of the cluster is used: `local-path` in k3d, a persistent disk in GKE.

The counter is stored in the table `pingpong`, which is created automatically on the first request.

## Service and Ingress

`ping-pong-svc` is a `NodePort` Service on port 2346 (target port 3000).
The path `/pingpong` is routed to it by the Ingress shared with Log output (`../log_output/manifests/ingress.yaml`).

- In GKE, the Ingress creates a Google Cloud HTTP load balancer, which reaches the Service through its NodePort and checks `/` for health.
- In k3d, Traefik handles the Ingress.

The Ingress does not set `ingressClassName`, so the default controller of each cluster is used.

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
curl localhost:3000/pingpong
curl localhost:3000/pings
```

Stop the database afterwards:

```bash
docker stop pingpong-db
```

## Build and push the image

```bash
docker build -t patrick11211/ping-pong:3.2 .
docker push patrick11211/ping-pong:3.2
```

## Deploy to GKE

Create a GKE cluster (see the course material), then connect kubectl to it:

```bash
gcloud container clusters get-credentials <cluster-name> --zone=<zone>
kubectl config current-context
```

Create the namespace and the Secret, then deploy Ping-pong and Log output (which contains the shared Ingress):

```bash
kubectl apply -f ../namespaces/
kubectl create secret generic postgres-secret -n exercises --from-literal=POSTGRES_PASSWORD=<your-password>
kubectl apply -f manifests/ -f ../log_output/manifests/
```

Wait until the Ingress has an address and all backends are `HEALTHY` (this can take several minutes):

```bash
kubectl get ingress -n exercises --watch
kubectl describe ingress log-output-ingress -n exercises
```

Then open `http://<ADDRESS>/pingpong`.

### Clean up

Delete the resources and the claim before deleting the cluster, so that the load balancer and the persistent disk are removed as well:

```bash
kubectl delete -f ../log_output/manifests/ -f manifests/
kubectl delete pvc --all -n exercises
gcloud container clusters delete <cluster-name> --zone=<zone>
gcloud compute disks list
```

## Deploy to k3d

```bash
kubectl config use-context k3d-k3s-default
kubectl apply -f ../namespaces/
kubectl create secret generic postgres-secret -n exercises --from-literal=POSTGRES_PASSWORD=<your-password>
kubectl apply -f manifests/ -f ../log_output/manifests/
```

If the StatefulSet already exists with different `volumeClaimTemplates`, delete it first (the PVC and its data are kept):

```bash
kubectl delete statefulset postgres-stset -n exercises
kubectl apply -f manifests/
```

Open http://localhost:8081/pingpong.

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