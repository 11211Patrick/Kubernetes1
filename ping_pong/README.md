# Ping-pong

A simple HTTP server with a request counter stored in a Postgres database.
The count is kept when the application or the database restarts.

The application and the database run in the namespace `exercises`.
The same manifests work both in a local k3d cluster and in Google Kubernetes Engine (GKE).

## Endpoints

- `/pingpong`: responds with `pong N` and increases the counter.
- `/pings`: responds with the current counter value without increasing it. Used by the Log output application inside the cluster.

If the database is not reachable, both endpoints respond with status 503.

## Database

Postgres runs as a StatefulSet (`manifests/postgres-statefulset.yaml`) with one replica and a headless Service `postgres-svc` (`manifests/postgres-service.yaml`).
Its data is stored in a PersistentVolumeClaim created from `volumeClaimTemplates`.
No `storageClassName` is set, so the default StorageClass of the cluster is used: `local-path` in k3d, a persistent disk in GKE.

The counter is stored in the table `pingpong`, which is created automatically on the first request.

## Service

`ping-pong-svc` is a `LoadBalancer` Service on port 2346 (target port 3000).

- In GKE, a cloud load balancer with a public IP is created.
- In k3d, the K3s ServiceLB exposes port 2346 on the nodes.
- Inside the cluster, Log output and the shared Ingress use the same Service on port 2346.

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

## Deploy to GKE

Create a GKE cluster (see the course material), then connect kubectl to it:

```bash
gcloud container clusters get-credentials <cluster-name> --zone=<zone>
kubectl config current-context
```

Create the namespace and the Secret, then deploy:

```bash
kubectl apply -f ../namespaces/
kubectl create secret generic postgres-secret -n exercises --from-literal=POSTGRES_PASSWORD=<your-password>
kubectl apply -f manifests/
```

Wait until the Service gets a public IP:

```bash
kubectl get svc ping-pong-svc -n exercises --watch
```

Then open `http://<EXTERNAL-IP>:2346/pingpong`.

### Clean up

Delete the resources and the claim before deleting the cluster, so that the persistent disk is removed as well:

```bash
kubectl delete -f manifests/
kubectl delete pvc --all -n exercises
gcloud container clusters delete <cluster-name> --zone=<zone>
gcloud compute disks list
```

## Deploy to k3d

```bash
kubectl config use-context k3d-k3s-default
kubectl apply -f ../namespaces/
kubectl create secret generic postgres-secret -n exercises --from-literal=POSTGRES_PASSWORD=<your-password>
kubectl apply -f manifests/
kubectl apply -f ../log_output/manifests/
```

If the StatefulSet already exists with different `volumeClaimTemplates`, delete it first (the PVC and its data are kept):

```bash
kubectl delete statefulset postgres-stset -n exercises
kubectl apply -f manifests/
```

Access through the shared Ingress: http://localhost:8081/pingpong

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