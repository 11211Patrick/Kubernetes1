# Log output

The application runs as two containers in a single pod, sharing an `emptyDir` volume:

- **generate-string**: generates a random string on startup and appends a line with a timestamp and the random string to a file every 5 seconds.
- **read-string**: serves `/status`, which shows the content of a configuration file, an environment variable, the latest line from the shared file and the number of ping-pongs.

The number of ping-pongs is fetched over HTTP from the Ping-pong application's `/pings` endpoint, through the Service `ping-pong-svc`.
Both applications run in the namespace `exercises`, so the short Service name works.
The same manifests work both in a local k3d cluster and in Google Kubernetes Engine (GKE).

Example response of `/status`:

```
file content: this text is from file
env variable: MESSAGE=hello world
2026-12-02T13:30:00.123Z: 0ebf4bba-1b04-42e2-b5e6-d3fe7beb8254.
Ping / Pongs: 3
```

If the Ping-pong application is not reachable, the count is shown as `unavailable`.

## Endpoints

- `/`: responds with `ok` and status 200. Used as a health check by the GKE Ingress load balancer; it does not call Ping-pong.
- `/status`: the output shown above. Exposed through the Ingress.

## Service and Ingress

`log-output-svc` is a `NodePort` Service on port 2345 (target port 3000).
The Ingress `log-output-ingress` (`manifests/ingress.yaml`) is shared with Ping-pong:

| Path | Service |
|---|---|
| `/status` | `log-output-svc` (Log output) |
| `/pingpong` | `ping-pong-svc` (Ping-pong) |

- In GKE, the Ingress creates a Google Cloud HTTP load balancer, which reaches the Services through their NodePorts and checks `/` of each backend for health.
- In k3d, Traefik handles the Ingress.

The Ingress does not set `ingressClassName`, so the default controller of each cluster is used.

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

See `../ping_pong/README.md` for creating the cluster, the namespace and the Secret. Then:

```bash
kubectl apply -f ../ping_pong/manifests/ -f manifests/
kubectl get ingress -n exercises --watch
kubectl describe ingress log-output-ingress -n exercises
```

When all backends are `HEALTHY`, open `http://<ADDRESS>/status` and `http://<ADDRESS>/pingpong`.

## Deploy to k3d

The cluster must map host port 8081 to the load balancer's port 80 (used by the Ingress):

```bash
k3d cluster create --port 8082:30080@agent:0 -p 8081:80@loadbalancer --agents 2
```

The namespace must be created first (see `../namespaces/README.md`), and the Ping-pong application must also be deployed (see `../ping_pong/README.md`).

```bash
kubectl apply -f ../namespaces/
kubectl apply -f manifests/
```

Check the status and the logs of each container:

```bash
kubectl get pods -n exercises
kubectl logs deployment/log-output-dep -c generate-string -n exercises
kubectl logs deployment/log-output-dep -c read-string -n exercises
```

Open http://localhost:8081/status.