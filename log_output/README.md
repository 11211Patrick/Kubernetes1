# Log output

The application runs as two containers in a single pod, sharing an `emptyDir` volume:

- **generate-string**: generates a random string on startup and appends a line with a timestamp and the random string to a file every 5 seconds.
- **read-string**: serves `/status`, which shows the content of a configuration file, an environment variable, the latest line from the shared file and the number of ping-pongs.

The number of ping-pongs is fetched over HTTP from the Ping-pong application's `/pings` endpoint, through the Service `ping-pong-svc`.
Both applications run in the namespace `exercises` in a local k3d cluster. The version for Google Kubernetes Engine (GKE) is tagged `3.4`.

Example response of `/status`:

```
file content: this text is from file
env variable: MESSAGE=hello world
2026-12-08T08:30:00.123Z: 0ebf4bba-1b04-42e2-b5e6-d3fe7beb8254.
Ping / Pongs: 3
```

If the Ping-pong application is not reachable, the count is shown as `unavailable`.

## Endpoints

- `/`: responds with `ok` and status 200. It does not call Ping-pong.
- `/status`: the output shown above. Exposed through the Gateway.
- `/ready`: responds with status 200 when the Ping-pong application answers `/pings` with status 200, and with status 503 otherwise. Used by the readiness probe and not written to the log.

## Readiness probe

The read-string container has a readiness probe that requests `/ready` on port 3000 every 5 seconds, starting 5 seconds after the container starts, with a timeout of 3 seconds. The generate-string container has no probe.

The readiness of Log output therefore depends on the whole chain: Log output → Ping-pong → database.
Without the database, Ping-pong is not ready, so `ping-pong-svc` has no endpoints, and read-string is not ready either. The pod shows `1/2`, because only generate-string is ready.
When the database becomes available, Ping-pong becomes ready, and then the pod becomes `2/2` automatically.

## Gateway API in k3d

The applications are exposed with the Kubernetes Gateway API. k3d has no Gateway API implementation by default, so Envoy Gateway is installed and Traefik is disabled.

| Resource | File | Purpose |
|---|---|---|
| GatewayClass `eg` | `../k3d/gatewayclass.yaml` | Hands Gateways of the class `eg` to Envoy Gateway (`gateway.envoyproxy.io/gatewayclass-controller`) |
| Gateway `exercises-gateway` | `manifests/gateway.yaml` | Entry point on port 80, which k3d maps to `localhost:8081` |
| HTTPRoute `log-output-route` | `manifests/httproute.yaml` | `/status` → `log-output-svc:2345` |
| HTTPRoute `ping-pong-route` | `../ping_pong/manifests/httproute.yaml` | `/pingpong` → `ping-pong-svc:2346`, rewritten to `/` |

`log-output-svc` is a `ClusterIP` Service on port 2345 (target port 3000).

## Configuration

The ConfigMap `log-output-config` (`manifests/configmap.yaml`) provides two values to read-string:

- `information.txt`: mounted as a file at `/usr/src/app/config/information.txt`
- `MESSAGE`: set as an environment variable

Changes to the file are picked up automatically after a short delay.
Changes to the environment variable require restarting the pod:

```bash
kubectl rollout restart deployment/log-output-dep -n exercises
```

## Environment variables

- `FILE_PATH`: path of the shared file (default: `/usr/src/app/files/log.txt`), used by both containers
- `PORT`: HTTP port of read-string (default: 3000)
- `PINGPONG_URL`: URL of the ping count (default: `http://ping-pong-svc:2346/pings`), also used by `/ready`
- `INFO_FILE`: path of the configuration file (default: `/usr/src/app/config/information.txt`)
- `MESSAGE`: a message shown in the response, set from the ConfigMap

## Run locally

Start the Ping-pong application first (see `../ping_pong/README.md`), then run each command in a separate terminal.
Use port 3001 for read-string, because Ping-pong already uses 3000:

```bash
FILE_PATH=/tmp/log.txt python generate_string/main.py
```

```bash
echo "this text is from file" > /tmp/information.txt
FILE_PATH=/tmp/log.txt INFO_FILE=/tmp/information.txt MESSAGE="hello world" PORT=3001 \
  PINGPONG_URL=http://localhost:3000/pings python read_string/main.py
```

```bash
curl localhost:3001/ready
curl localhost:3001/status
```

## Build and push the images

```bash
docker build -t patrick11211/generate-string:1.10 generate_string
docker build -t patrick11211/read-string:4.1 read_string
docker push patrick11211/generate-string:1.10
docker push patrick11211/read-string:4.1
```

## Deploy to k3d

Create the cluster without Traefik, install Envoy Gateway and the GatewayClass:

```bash
k3d cluster create --agents 2 -p 8081:80@loadbalancer --port 8082:30080@agent:0 --k3s-arg '--disable=traefik@server:0'
kubectl apply --server-side -f https://github.com/envoyproxy/gateway/releases/latest/download/install.yaml
kubectl -n envoy-gateway-system rollout status deployment/envoy-gateway --timeout=180s
kubectl apply -f ../k3d/gatewayclass.yaml
```

Traefik is disabled, because it already occupies port 80 of the cluster load balancer, which the Envoy Gateway also needs.

See `../ping_pong/README.md` for the namespace and the Secret. Then deploy both applications:

```bash
kubectl apply -f manifests/ -f ../ping_pong/manifests/
kubectl get gateway -n exercises
```

Then open `http://localhost:8081/status` and `http://localhost:8081/pingpong`.

Check the status and the logs of each container:

```bash
kubectl get pods -n exercises
kubectl logs deployment/log-output-dep -c generate-string -n exercises
kubectl logs deployment/log-output-dep -c read-string -n exercises
```