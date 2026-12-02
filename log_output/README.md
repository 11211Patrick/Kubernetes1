# Log output

The application runs as two containers in a single pod, sharing an `emptyDir` volume:

- **generate-string**: generates a random string on startup and appends a line with a timestamp and the random string to a file every 5 seconds.
- **read-string**: serves `/status`, which shows the content of a configuration file, an environment variable, the latest line from the shared file and the number of ping-pongs.

The number of ping-pongs is fetched over HTTP from the Ping-pong application's `/pings` endpoint, through the Service `ping-pong-svc`.
Both applications run in the namespace `exercises`, so the short Service name works.

Example response of `/status`:

```
file content: this text is from file
env variable: MESSAGE=hello world
2026-12-02T15:30:00.123Z: 0ebf4bba-1b04-42e2-b5e6-d3fe7beb8254.
Ping / Pongs: 3
```

If the Ping-pong application is not reachable, the count is shown as `unavailable`.

## Endpoints

- `/`: responds with `ok` and status 200. Used as a health check by the GKE load balancer; it does not call Ping-pong.
- `/status`: the output shown above. Exposed through the Gateway.

## Gateway API

The applications are exposed with the Kubernetes Gateway API in Google Kubernetes Engine (GKE):

| Resource | File | Purpose |
|---|---|---|
| Gateway `exercises-gateway` | `manifests/gateway.yaml` | Entry point: a Google Cloud external Application Load Balancer listening on port 80 (`gke-l7-global-external-managed`) |
| HTTPRoute `log-output-route` | `manifests/httproute.yaml` | `/status` → `log-output-svc:2345` |
| HTTPRoute `ping-pong-route` | `../ping_pong/manifests/httproute.yaml` | `/pingpong` → `ping-pong-svc:2346` |

Each application defines its own HTTPRoute and attaches it to the shared Gateway with `parentRefs`.

`log-output-svc` is a `ClusterIP` Service on port 2345 (target port 3000).
The GKE Gateway uses container-native load balancing and sends traffic directly to the pods, so a NodePort is not needed.

These manifests target GKE. To run the applications in a local k3d cluster with Ingress, use the version tagged `3.2`.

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
- `PINGPONG_URL`: URL of the ping count (default: `http://ping-pong-svc:2346/pings`)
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
curl localhost:3001/
curl localhost:3001/status
```

## Build and push the images

```bash
docker build -t patrick11211/generate-string:1.10 generate_string
docker build -t patrick11211/read-string:3.2 read_string
docker push patrick11211/generate-string:1.10
docker push patrick11211/read-string:3.2
```

## Deploy to GKE

The cluster must have the Gateway API enabled:

```bash
gcloud container clusters update <cluster-name> --gateway-api=standard --zone=<zone>
kubectl get gatewayclass
```

See `../ping_pong/README.md` for the namespace and the Secret. Then deploy both applications:

```bash
kubectl apply -f manifests/ -f ../ping_pong/manifests/
```

Wait until the Gateway has an address and is programmed, and both routes are accepted:

```bash
kubectl get gateway -n exercises --watch
kubectl describe httproute log-output-route -n exercises
```

Then open `http://<ADDRESS>/status` and `http://<ADDRESS>/pingpong`.

Check the status and the logs of each container:

```bash
kubectl get pods -n exercises
kubectl logs deployment/log-output-dep -c generate-string -n exercises
kubectl logs deployment/log-output-dep -c read-string -n exercises
```