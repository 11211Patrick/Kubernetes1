# Log output

The application runs as two containers in a single pod, sharing an `emptyDir` volume:

- **generate-string**: generates a random string on startup and appends a line with a timestamp and the random string to a file every 5 seconds.
- **read-string**: serves `/status`, which shows the content of a configuration file, an environment variable, the latest line from the shared file and the number of ping-pongs.

The number of ping-pongs is fetched over HTTP from the Ping-pong application's `/pings` endpoint, through the Service `ping-pong-svc`.
Both applications run in the namespace `exercises` in a local k3d cluster. The version for Google Kubernetes Engine (GKE) is tagged `3.4`.

Since exercise 4.7, Log output is deployed with GitOps: Argo CD keeps the cluster in sync with this folder in the `main` branch, and a GitHub Actions workflow builds the images. See [GitOps](#gitops).

Example response of `/status`:

```
file content: this text is deployed by Argo CD
env variable: MESSAGE=hello world
2026-12-15T06:30:00.123Z: 0ebf4bba-1b04-42e2-b5e6-d3fe7beb8254.
Ping / Pongs: 3
Deployed with GitOps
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

## GitOps

The Git repository is the single source of truth for Log output. Nothing is applied with `kubectl` for a release:

```text
push code to main → workflow builds and pushes both images, tagged with the commit SHA → workflow commits the new tags in kustomization.yaml → Argo CD detects the change and syncs → the Deployment rolls out a new pod
```

### Release workflow

`.github/workflows/log-output.yaml` runs on a push to `main` that changes `generate_string/`, `read_string/` or the workflow itself. It:

1. logs in to Docker Hub with the repository secrets `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN`
2. builds and pushes `patrick11211/generate-string` and `patrick11211/read-string`, both tagged with the commit SHA, so every release has a unique tag
3. runs `kustomize edit set image` in this folder to write the new tags into `kustomization.yaml`
4. commits `kustomization.yaml` back to `main` with `EndBug/add-and-commit`, which needs `permissions: contents: write`

The commit is pushed with the `GITHUB_TOKEN`, so it does not start another workflow run. A `concurrency` group makes a second run wait for the first, so two runs never push to `main` at the same time.

Changes to the manifests only, such as the ConfigMap, do not run the workflow. They need no new image, and Argo CD applies them directly.

Because the workflow commits to `main`, run `git pull` after each release before making the next change locally.

### Argo CD Application

`../argocd/log-output-application.yaml` defines the Application `log-output` in the namespace `argocd`:

- source: this repository, branch `main`, path `log_output`
- destination: the namespace `exercises` in the same cluster
- automated sync with `prune`, which deletes resources removed from the repository, and `selfHeal`, which reverts manual changes in the cluster, such as `kubectl scale`

Argo CD checks the repository about every 3 minutes. **REFRESH** in the Argo CD UI checks it immediately.

`kustomization.yaml` lists the five manifests in `manifests/` and sets the image tags. The tags written in `manifests/deployment.yaml` are overridden by it.

The cluster infrastructure is set up by hand and is not managed by Argo CD: Envoy Gateway, the GatewayClass, Argo CD itself, the namespace `exercises`, and Ping-pong with its Secret.

## Gateway API in k3d

The applications are exposed with the Kubernetes Gateway API. k3d has no Gateway API implementation by default, so Envoy Gateway is installed and Traefik is disabled.

| Resource | File | Purpose |
|---|---|---|
| GatewayClass `eg` | `../k3d/gatewayclass.yaml` | Hands Gateways of the class `eg` to Envoy Gateway (`gateway.envoyproxy.io/gatewayclass-controller`) |
| Gateway `exercises-gateway` | `manifests/gateway.yaml` | Entry point on port 80, which k3d maps to `localhost:8081` |
| HTTPRoute `log-output-route` | `manifests/route.yaml` | `/status` → `log-output-svc:2345` |
| HTTPRoute `ping-pong-route` | `../ping_pong/manifests/httproute.yaml` | `/pingpong` → `ping-pong-svc:2346`, rewritten to `/` |

`log-output-svc` is a `ClusterIP` Service on port 2345 (target port 3000).

## Configuration

The ConfigMap `log-output-config` (`manifests/configmap.yaml`) provides two values to read-string:

- `information.txt`: mounted as a file at `/usr/src/app/config/information.txt`
- `MESSAGE`: set as an environment variable

To change them, edit `manifests/configmap.yaml`, then commit and push. Argo CD applies the new ConfigMap.
Changes to the file are picked up by the running pod automatically after a short delay.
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

## Build the images

The images deployed to the cluster are built by the release workflow. To build them locally for testing:

```bash
docker build -t patrick11211/generate-string:local generate_string
docker build -t patrick11211/read-string:local read_string
```

## Deploy to k3d

### Cluster and Envoy Gateway

Create the cluster without Traefik, install Envoy Gateway and the GatewayClass:

```bash
k3d cluster create --agents 2 -p 8081:80@loadbalancer --port 8082:30080@agent:0 --k3s-arg '--disable=traefik@server:0'
kubectl apply --server-side -f https://github.com/envoyproxy/gateway/releases/latest/download/install.yaml
kubectl -n envoy-gateway-system rollout status deployment/envoy-gateway --timeout=180s
kubectl apply -f ../k3d/gatewayclass.yaml
```

Traefik is disabled, because it already occupies port 80 of the cluster load balancer, which the Envoy Gateway also needs.

### Ping-pong

See `../ping_pong/README.md` for the namespace, the Secret and Argo Rollouts. Then deploy Ping-pong:

```bash
kubectl apply -f ../ping_pong/manifests/
```

### Argo CD

Install Argo CD and wait for its server:

```bash
kubectl create namespace argocd
kubectl apply -n argocd --server-side --force-conflicts -f https://raw.githubusercontent.com/argoproj/argo-cd/stable/manifests/install.yaml
kubectl -n argocd rollout status deployment/argocd-server --timeout=300s
```

`--server-side` is needed, because some of the Argo CD CRDs are larger than the 262144-byte limit of the `last-applied-configuration` annotation that a client-side apply writes.

The Service `argocd-server` is kept as `ClusterIP`. A `LoadBalancer` would compete with the Gateways for port 80 of the k3d load balancer. Open the UI with a port-forward:

```bash
kubectl port-forward svc/argocd-server -n argocd 8080:443
```

In WSL, add `--address 0.0.0.0` so that the browser in Windows can reach it.
Open `https://localhost:8080` and log in as `admin` with the initial password:

```bash
kubectl get secret argocd-initial-admin-secret -n argocd -o jsonpath='{.data.password}' | base64 -d; echo
```

Do not commit the password.

### Repository secrets

Create a Docker Hub personal access token with Read & Write permission, then store the username and the token as repository secrets.
The token is entered at the prompt, so that it is not saved in the shell history:

```bash
gh secret set DOCKERHUB_USERNAME --body patrick11211
gh secret set DOCKERHUB_TOKEN
```

### Application

Create the Application. Argo CD then deploys Log output from the repository:

```bash
kubectl apply -f ../argocd/log-output-application.yaml
kubectl get application -n argocd
```

The Application should become `Synced` and `Healthy`. Then open `http://localhost:8081/status` and `http://localhost:8081/pingpong`.

Only one Gateway can hold port 80 of the k3d load balancer. If another Gateway already holds it, `exercises-gateway` stays pending. Reach Log output with a port-forward instead:

```bash
kubectl port-forward svc/log-output-svc -n exercises 2345:2345
curl localhost:2345/status
```

### Test GitOps

- Change `information.txt` in `manifests/configmap.yaml`, then commit and push. The `file content` line of `/status` changes without any `kubectl` command.
- Change the response in `read_string/main.py`, then commit and push. The workflow releases new images, Argo CD rolls out a new pod, and `/status` shows the change. Run `git pull` afterwards.
- Scale the Deployment by hand. Argo CD reverts it to the replica count in the repository within seconds:

```bash
kubectl scale deployment/log-output-dep -n exercises --replicas=3
kubectl get pods -n exercises -l app=log-output --watch
```

Check the status, the images and the logs of each container:

```bash
kubectl get pods -n exercises
kubectl get pods -n exercises -l app=log-output -o jsonpath='{.items[*].spec.containers[*].image}{"\n"}'
kubectl logs deployment/log-output-dep -c generate-string -n exercises
kubectl logs deployment/log-output-dep -c read-string -n exercises
```