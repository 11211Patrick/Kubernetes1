# Monitoring

Prometheus, Loki, Grafana and Alloy, installed with Helm into the namespace `monitoring`.

| Tool | Role | Values file |
|---|---|---|
| Prometheus | Collects metrics | `prom-values.yaml` |
| Loki | Stores logs | `loki-values.yaml` |
| Alloy | Collects the logs of all pods on each node and sends them to Loki | `alloy-values.yaml` |
| Grafana | Shows metrics and logs | `grafana-values.yaml` |

The tools run in their own namespace and observe applications in all namespaces.

## Install

```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo add grafana https://grafana.github.io/helm-charts
helm repo update
```

```bash
helm upgrade --install prom prometheus-community/prometheus -n monitoring --create-namespace --values prom-values.yaml
helm upgrade --install loki grafana/loki -n monitoring --values loki-values.yaml
helm upgrade --install alloy grafana/alloy -n monitoring --values alloy-values.yaml
helm upgrade --install grafana grafana/grafana -n monitoring --values grafana-values.yaml
```

## Access Grafana

```bash
kubectl port-forward -n monitoring svc/grafana 3000:80
```

Open http://localhost:3000 and log in as `admin`.

## Example queries

Logs of the project (Loki):

```
{namespace="project"}
```

Number of pods per namespace (Prometheus):

```
count by (namespace) (kube_pod_info)
```