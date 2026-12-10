# Ping-pong

A simple HTTP server with a request counter stored in a Postgres database.
The count is kept when the application or the database restarts.

The application and the database run in the namespace `exercises` in a local k3d cluster, exposed with the Gateway API through Envoy Gateway.
The application is deployed as an Argo Rollouts `Rollout` with a canary strategy: an update is reverted automatically if the CPU usage of the namespace rises above a limit.
The version for Google Kubernetes Engine (GKE) is tagged `3.4`.

## Endpoints

- `/`: responds with `pong N` and increases the counter. Exposed through the Gateway as `/pingpong`.
- `/pings`: responds with the current counter value without increasing it. Used by the Log output application inside the cluster.
- `/healthz`: responds with `ok` and status 200. It does not touch the database.
- `/ready`: responds with status 200 when the application can connect to the database (it runs `SELECT 1`), and with status 503 otherwise. Used by the readiness probe.

If the database is not reachable, `/` and `/pings` respond with status 503.
`/healthz` and `/ready` are not written to the log, because they are called every few seconds.

## Canary updates with Argo Rollouts

The application is a `Rollout` (`manifests/rollout.yaml`) instead of a `Deployment`. The Pod template is the same as before; the differences are the `apiVersion` (`argoproj.io/v1alpha1`), the `kind`, two replicas, and the canary strategy:

```yaml
strategy:
  canary:
    steps:
      - setWeight: 50
      - analysis:
          templates:
            - templateName: cpu-usage
```

When the Pod template changes (for example a new image):

1. `setWeight: 50`: one of the two pods runs the new version (the canary), and the other one keeps the old version (the stable).
2. `analysis`: Argo Rollouts creates an AnalysisRun from the AnalysisTemplate `cpu-usage` and waits for its result.
3. If the analysis succeeds, all pods are updated to the new version, which becomes the new stable version.
   If it fails, the update is aborted: the canary is removed and all pods run the old version again.

The first creation of a Rollout skips the steps and starts all pods at once, because there is no older version to compare with.

### The AnalysisTemplate

The AnalysisTemplate `cpu-usage` (`manifests/analysistemplate.yaml`) follows the CPU usage of all containers in the namespace `exercises`:

```
sum(rate(container_cpu_usage_seconds_total{namespace="exercises", container!=""}[5m]))
```

- `container_cpu_usage_seconds_total` is the CPU time used by each container, collected by Prometheus from cAdvisor in the kubelet.
- `rate(...[5m])` turns it into the number of CPU cores used per second, averaged over 5 minutes.
- `container!=""` leaves out the series that cAdvisor reports for the whole pod, which would otherwise be counted twice.
- `sum(...)` adds all containers of the namespace together.

The query is run once a minute, six times (`interval: 1m`, `count: 6`), so the analysis covers 5 minutes after the canary has started.
Each measurement succeeds when `len(result) > 0 && result[0] < 0.1`. With `failureLimit: 0`, a single failed measurement fails the whole analysis and reverts the update.
If Prometheus returns no data, the measurement also fails, so an update is never accepted without a measurement.

Prometheus is the Helm release `prom` (chart `prometheus-community/prometheus`) in the namespace `monitoring`. The AnalysisRun reaches it inside the cluster at `http://prom-prometheus-server.monitoring.svc.cluster.local:80`.

### Choosing the limit

The normal CPU usage was measured in Prometheus before choosing the limit:

| Container | CPU (cores) |
|---|---|
| `ping-pong` | 0.0094 |
| `postgres` | 0.0052 |
| `read-string` | 0.0007 |
| `generate-string` | 0.00006 |
| Whole namespace | 0.015 |

The limit is `0.1` cores (100m), about six times the normal usage. It is not reached by normal variation, but a new version that uses clearly more CPU, for example because of a busy loop, is reverted.

### Testing the analysis

The kubectl plugin of Argo Rollouts is used to watch the rollout and to retry it:

```bash
curl -LO https://github.com/argoproj/argo-rollouts/releases/latest/download/kubectl-argo-rollouts-linux-amd64
chmod +x ./kubectl-argo-rollouts-linux-amd64
sudo mv ./kubectl-argo-rollouts-linux-amd64 /usr/local/bin/kubectl-argo-rollouts
```

**A limit that is too low stops the update.** The limit in the cluster was temporarily set to `0.0001`, and a new image was deployed:

```bash
sed 's/< 0\.1$/< 0.0001/' manifests/analysistemplate.yaml | kubectl apply -f -
kubectl argo rollouts set image ping-pong-dep ping-pong=patrick11211/ping-pong:4.4 -n exercises
kubectl argo rollouts get rollout ping-pong-dep -n exercises --watch
```

The first measurement (about 0.015) was above the limit, the AnalysisRun failed, and the rollout was aborted (`Degraded`). The canary pod was removed, and both pods kept running `patrick11211/ping-pong:4.1`.

**A suitable limit lets the update through.** After restoring the limit, the update was retried:

```bash
kubectl apply -f manifests/analysistemplate.yaml
kubectl argo rollouts retry rollout ping-pong-dep -n exercises
kubectl argo rollouts get rollout ping-pong-dep -n exercises --watch
```

All six measurements were below `0.1`, the AnalysisRun succeeded after about 5 minutes, and both pods were updated to `patrick11211/ping-pong:4.4`.

The results of the analyses can be listed with:

```bash
kubectl get analysisrun -n exercises
```

## Readiness probe

The Rollout has a readiness probe that requests `/ready` on port 3000 every 5 seconds, starting 5 seconds after the container starts, with a timeout of 3 seconds.

While the database is not available, the pod is not ready (`0/1`): the Service `ping-pong-svc` does not send traffic to it, and an update does not continue with it. When the database becomes available, the pod becomes ready (`1/1`) automatically.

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

`ping-pong-svc` is a `ClusterIP` Service on port 2346 (target port 3000). It selects the pods by the label `app: ping-pong`, so during an update it sends traffic to both the stable and the canary pod.
The HTTPRoute `ping-pong-route` (`manifests/httproute.yaml`) is attached to the Gateway `exercises-gateway` defined in `../log_output/manifests/gateway.yaml`.

The route matches the path prefix `/pingpong` and uses a `URLRewrite` filter to replace the prefix with `/` before the request is sent to the application:

```
GET http://localhost:8081/pingpong  →  Gateway rewrites the path  →  GET / in the ping-pong pod
```

## Configuration

- `PORT`: HTTP port (default: 3000)
- `PGHOST`, `PGUSER`, `PGDATABASE`, `PGPASSWORD`: database connection, read by psycopg

The database password is stored in the Secret `postgres-secret`, which is not included in the repository.
Postgres reads it as `POSTGRES_PASSWORD`, and the Ping-pong Rollout passes the same value as `PGPASSWORD`.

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
docker build -t patrick11211/ping-pong:4.4 .
docker push patrick11211/ping-pong:4.4
```

## Deploy to k3d

The cluster is created without Traefik, and Envoy Gateway handles the Gateway API. See `../log_output/README.md` for creating the cluster and installing Envoy Gateway.

Install Argo Rollouts and Prometheus:

```bash
kubectl create namespace argo-rollouts
kubectl apply --server-side -n argo-rollouts -f https://github.com/argoproj/argo-rollouts/releases/latest/download/install.yaml
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo update
helm upgrade --install prom prometheus-community/prometheus --namespace monitoring --create-namespace
```

Create the namespace and the Secret, then deploy Ping-pong and Log output (which contains the Gateway):

```bash
kubectl apply -f ../namespaces/exercises.yaml
kubectl create secret generic postgres-secret -n exercises --from-literal=POSTGRES_PASSWORD=<your-password>
kubectl apply -f manifests/ -f ../log_output/manifests/
```

If the cluster still has the old `Deployment` `ping-pong-dep`, delete it first, because it selects the same pods as the Rollout:

```bash
kubectl delete deployment ping-pong-dep -n exercises
```

Then open `http://localhost:8081/pingpong`.

The project's Gateway (`project-gateway`) also uses port 80. In k3d each port of the load balancer can be used by only one Gateway, so `exercises-gateway` gets an address only when `project-gateway` does not exist. The canary analysis does not use the Gateway.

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