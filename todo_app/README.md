# Todo app

The frontend of the project. It renders the todo page on the server, shows a random image, sends new todos to the todo backend with an HTML form, and lets the user mark todos as done.

The project is deployed with Kustomize, using a common base and one overlay per environment:

- `overlays/staging` and `overlays/production`: two environments in a local k3d cluster with Envoy Gateway, each in its own namespace, deployed with GitOps by Argo CD. Every commit to `main` is deployed to staging, and every tag to production; see [GitOps](#gitops).
- `overlays/gke`: Google Kubernetes Engine (GKE), deployed by GitHub Actions with `kubectl`. The workflow is currently disabled.

## Endpoints

- `/`: the todo page. The todos are fetched from the todo backend when the page is rendered. Each todo that is not done has a "Mark done" button, and the page has a "break the app" button. Under the title, the page shows "Deployed with GitOps to staging and production".
- `/image`: the cached random image.
- `/healthz`: responds with `ok` and status 200 while the app is healthy, and with status 500 after it has been broken. Used by the liveness probe.
- `/ready`: responds with status 200 when the todo backend is ready (`TODO_BACKEND_READY_URL` responds with 200), and with status 503 otherwise. Used by the readiness probe.
- `POST /break`: marks the app as unhealthy and redirects to `/`. Sent by the "break the app" button.
- `/shutdown`: stops the server, used to test that the image survives a container restart.

`/healthz` and `/ready` are not written to the log, because they are called every few seconds.

## Marking todos as done

The todo backend returns every todo with an `id` and a `done` field. The page shows them in two ways:

- A todo that is not done has a "Mark done" button.
- A todo that is done is shown in grey and struck through, with the text "Done" instead of the button.

Marking a todo as done is a `PUT /todos/<id>` request to the todo backend. An HTML form can only send GET and POST requests, so the button cannot be a form like "Send". Instead, a short script on the page sends the request with `fetch`:

```javascript
fetch("/todos" + "/" + button.dataset.id, { method: "PUT" })
```

The id comes from the attribute `data-id` of the button, and `/todos` is `TODO_POST_URL`. The request goes from the browser to the Gateway, which routes every path under `/todos` to the todo backend. When the backend responds with a success status, the script reloads the page, and the todo is shown as done. If the request fails, the button is enabled again and an alert shows the status.

The backend and the todo app of version 4.5 must be deployed together, because the format of the backend's `GET /todos` changed from a list of strings to a list of objects; see `../todo_backend/README.md`.

## Health checks and probes

The app keeps a flag `HEALTHY`, which is `True` when the process starts. Pressing "break the app" sets it to `False`. After that, every page except the two probe endpoints shows a "System Failure" page, and `/healthz` responds with status 500.

The deployment (`manifests/deployment.yaml`) has two probes:

| Probe | Path | Settings | When it fails |
|---|---|---|---|
| Readiness | `/ready` | every 5 s, after 5 s, timeout 3 s | The pod is not ready: the Service sends no traffic to it, and a rolling update does not replace ready pods with it. The container is not restarted. |
| Liveness | `/healthz` | every 5 s, after 10 s, timeout 3 s, 3 failures | The kubelet restarts the container. |

When the app is broken, the liveness probe fails three times in a row, so the container is restarted after about 15 seconds. The new process starts with `HEALTHY = True`, and the app works again. The restart is visible in the `RESTARTS` column:

```bash
kubectl get po -n staging
kubectl describe pod -n staging -l app=todo-app
```

The readiness of the app depends on the whole chain: todo app → todo backend → database. When the database is not available, the backend is not ready, and then the app is not ready either; neither is restarted. This can be tested by scaling the database down and up:

```bash
kubectl scale statefulset postgres-stset -n staging --replicas=0
kubectl scale statefulset postgres-stset -n staging --replicas=1
```

With GitOps, Argo CD's `selfHeal` reverts the manual scale-down to the replica count in the repository within seconds, so the outage is short.

## Image cache

The image is downloaded from `IMAGE_URL` and stored in `IMAGE_DIR`, which is on a persistent volume.
The same image is served for `CACHE_SECONDS`. After that, the old image is still served once while a new one is downloaded in the background.

## Configuration

The ConfigMap `todo-app-config` (`manifests/configmap.yaml`) is passed to the container with `envFrom`:

- `PORT`: HTTP port (8080)
- `TODO_BACKEND_URL`: URL used inside the cluster to fetch the todos (`http://todo-backend-svc:2345/todos`)
- `TODO_BACKEND_READY_URL`: URL used by `/ready` to check the backend (`http://todo-backend-svc:2345/ready`)
- `TODO_POST_URL`: the `action` of the form in the browser (`/todos`)
- `TODO_MAX_LENGTH`: maximum length of a todo in the form (140)
- `IMAGE_DIR`: directory of the cached image
- `IMAGE_URL`: source of the random image
- `CACHE_SECONDS`: how long an image is shown (600)

All variables are required. The application stops at startup if one is missing.

The Service names in the configuration are short names, so they are resolved within the namespace of the environment.

## Storage

The PersistentVolumeClaim `app-claim` (`manifests/persistentvolumeclaim.yaml`) has no `storageClassName`, so the default StorageClass of the cluster is used (`local-path` in k3d, a persistent disk in GKE).

The volume is `ReadWriteOnce`. With the default `RollingUpdate` strategy, a new pod on another node could not attach the volume while the old pod still holds it, and the rollout would get stuck. The deployment therefore uses the `Recreate` strategy: the old pod is stopped before the new one starts. This causes a short downtime on every deployment.

A liveness restart does not create a new pod; only the container in the same pod is restarted, so the volume stays attached.

## Resource requests and limits

Usage was measured in GKE with `kubectl top pods -n project --containers`, once when idle and once right after sending 300 requests to the front page:

| Container | Idle CPU | Peak CPU | Idle memory | Peak memory |
|---|---|---|---|---|
| `postgres` | 1m | 59m | 38Mi | 38Mi |
| `todo-app` | 2m | 21m | 20Mi | 20Mi |
| `todo-backend` | 1m | 102m | 25Mi | 25Mi |

| Workload | Container | CPU request | Memory request | CPU limit | Memory limit |
|---|---|---|---|---|---|
| Deployment `todo-app-dep` | `todo-app` | 10m | 32Mi | 100m | 128Mi |
| Deployment `todo-backend-dep` | `todo-backend` | 10m | 32Mi | 400m | 128Mi |
| StatefulSet `postgres-stset` | `postgres` | 10m | 64Mi | 250m | 256Mi |
| CronJob `wiki-todo-cronjob` | `wiki-todo` | 10m | 16Mi | 100m | 64Mi |
| CronJob `todo-backup-cronjob` (GKE only) | `dump` (init container) | 10m | 32Mi | 200m | 256Mi |
| CronJob `todo-backup-cronjob` (GKE only) | `upload` | 50m | 128Mi | 500m | 512Mi |

- CPU requests are 10m: a smaller request would get almost no CPU time when the node is busy.
- Memory requests are the idle usage rounded up. CPU limits are about four to five times the measured peak, because exceeding them only slows the container down.
- Memory limits are at least twice the measured peak. Postgres gets 256Mi, because its shared buffer cache defaults to 128 MB and fills up as the data grows.
- The CronJob containers run only for seconds; they were verified by running each job manually.

## Kustomize structure

| Directory | Contents |
|---|---|
| `../namespaces` | The Namespace `project`, used only by the GKE overlay. In k3d, the namespaces `staging` and `production` are created by hand |
| `manifests` | The todo app: ConfigMap, PVC, Deployment, Service, Gateway `project-gateway` (class `eg`) and HTTPRoute `todo-app-route` |
| `../todo_backend/manifests` | The backend, Postgres and the HTTPRoute `todo-backend-route` |
| `../todo_cronjob/manifests` | The wiki todo CronJob |
| `../todo_backup/manifests` | The database backup CronJob, used by the overlays `production` and `gke` |
| `../broadcaster/manifests` | The broadcaster, which handles the todo events from NATS (k3d only) |
| `../overlays/staging` | Namespace `staging`: the base and the broadcaster, with the Gateway patched to port 8000. The image tags are the commit SHA of the latest commit to `main` that changed the code, written by the staging workflow |
| `../overlays/production` | Namespace `production`: the base, the broadcaster and the database backup, with `BROADCASTER_MODE` patched to `forward`. The image tags are set by the production workflow, only on the branch `production` |
| `../overlays/gke` | The base, plus the GKE HealthCheckPolicies and the database backup, with the Gateway patched to `gke-l7-global-external-managed` |

The base manifests set `namespace: project`. The field `namespace` of the overlays `staging` and `production` replaces it in every resource. The Service names in the configuration are short names, so each environment uses its own backend, database and NATS.

Each base directory has its own `kustomization.yaml`, because an overlay may read files only in or below its own directory, but it may reference other directories that contain a `kustomization.yaml`. The base cannot be the root of the repository, because Kustomize rejects an overlay that references a parent of its own directory.

Preview the result of an overlay without applying it:

```bash
kubectl kustomize overlays/staging
kubectl kustomize overlays/production
kubectl kustomize overlays/gke
```

## GitOps

Since exercise 4.9, the project runs in two environments in the local k3d cluster, each in its own namespace and deployed with GitOps by Argo CD:

| | Staging | Production |
|---|---|---|
| Namespace | `staging` | `production` |
| Deployed when | every commit to `main` | a tag is pushed |
| Argo CD follows | the branch `main`, path `overlays/staging` | the branch `production`, path `overlays/production` |
| Image tags | the commit SHA | the name of the Git tag, for example `4.9` |
| Broadcaster | `log`: only writes the messages to the log | `forward`: sends them to the chat service |
| Database backup | no | yes, once a day |
| Address | Gateway on port 8000, reached with a port-forward | Gateway on port 80, `http://localhost:8081/` |

```text
commit to main → staging workflow builds the images, tagged with the commit SHA → commits the tags in overlays/staging on main → Argo CD syncs staging
```

```text
push a tag → production workflow builds the images of the tagged commit, tagged with the tag name → commits the tags in overlays/production on top of the tagged commit → force pushes it as the branch production → Argo CD syncs production
```

### Staging workflow

`.github/workflows/project-staging.yaml` runs on a push to `main` that changes the code in `todo_app/`, `todo_backend/` or `broadcaster/`, or the workflow itself. Changes to `manifests/`, README files and images (`*.png`) in those directories are excluded with `!` patterns, which override the patterns above them. The workflow:

1. logs in to Docker Hub with the repository secrets `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN`
2. builds and pushes `patrick11211/todo-app`, `patrick11211/todo-backend` and `patrick11211/broadcaster`, all tagged with the commit SHA
3. runs `kustomize edit set image` in `overlays/staging` to write the new tags
4. commits `overlays/staging/kustomization.yaml` back to `main` with `EndBug/add-and-commit`, which needs `permissions: contents: write`

All three images are rebuilt on every release, so their tags are always the same, and all three Deployments roll out even if only one of them changed. The CronJobs use public images and need no build.

Commits that change only manifests do not run the workflow. They need no new image, and Argo CD applies them to staging directly, so every commit to `main` is deployed to staging.

The Log output workflow (`.github/workflows/log-output.yaml`) also commits to `main`. If both run at the same time, the one that pushes second would be rejected, because `main` has moved on. Both workflows therefore pull with `--rebase --autostash` before pushing (the `pull` input of add-and-commit), so that the second commit is placed on top of the first. They change different files, so the rebase has no conflicts. Each workflow has its own `concurrency` group, so that the same workflow never runs twice at the same time. A shared group is not used, because GitHub cancels a pending run when a newer one joins the same group, and a release of the other workflow could be lost.

The commit is pushed with the `GITHUB_TOKEN`, so it does not start another workflow run. Run `git pull` after each release before making the next change locally.

### Production workflow

`.github/workflows/project-production.yaml` runs when any tag is pushed. It checks out the tagged commit, builds and pushes the three images tagged with the name of the tag (`$GITHUB_REF_NAME`), and runs `kustomize edit set image` in `overlays/production`. Then it creates the branch `production` from the tagged commit, commits `overlays/production/kustomization.yaml` on it as `github-actions[bot]`, and force pushes the branch.

The production Application follows the branch `production`, not `main`. If it followed `main`, a change to a base manifest on `main` would reach production immediately, without a tag. On the branch `production`, every file is exactly as in the tagged commit, except for the image tags. On `main`, `overlays/production/kustomization.yaml` therefore has no `images` section.

The branch `production` always shows only the current release: the tagged commit plus one commit with the image tags. That commit is not on `main`, so the next release cannot be pushed on top of it, and the branch is replaced with a force push. The history of the releases is kept in the tags: each tag is one release, and it points to the exact code that was deployed. To roll back, re-run the production workflow of an older tag in the Actions tab of GitHub.

The commit is pushed with the `GITHUB_TOKEN`, so it does not start another workflow run, and the staging and Log output workflows do not run for tags, because they are limited to the branch `main`.

### Argo CD Applications

`../argocd/staging-application.yaml` and `../argocd/production-application.yaml` define the Applications `staging` and `production` in the namespace `argocd`. Both use automated sync with `prune`, which deletes resources removed from the repository, and `selfHeal`, which reverts manual changes in the cluster, such as `kubectl scale`.

Argo CD checks the repository about every 3 minutes. **REFRESH** in the Argo CD UI checks it immediately, and so does this command:

```bash
kubectl annotate application staging -n argocd argocd.argoproj.io/refresh=normal --overwrite
```

To remove an Application without its resources, use `kubectl delete application <name> -n argocd`. The Applications have no `resources-finalizer`, so their resources are kept. Deleting an Application in the Argo CD UI with cascading deletion would also delete its resources, including the database.

The following are set up by hand and are not managed by Argo CD: Envoy Gateway and the GatewayClass, Argo CD itself, the namespaces `staging` and `production`, the Secrets, and NATS, which is installed with Helm. The overlays do not include the namespaces, so deleting an Application never deletes a namespace with its Secrets.

| Secret | Staging | Production |
|---|---|---|
| `postgres-secret` | yes | yes |
| `broadcaster-secret` | no | yes |
| `storage-sa-key` | no | yes, for the database backup; see `../todo_backend/README.md` |

Values that a container reads from a ConfigMap with `envFrom` are read only at startup, so after such a change, restart the Deployment:

```bash
kubectl rollout restart deployment/<name> -n <namespace>
```

## Deploy to k3d

### Cluster, Envoy Gateway and Argo CD

Create the cluster without Traefik, install Envoy Gateway and the GatewayClass `eg` (see `../log_output/README.md`):

```bash
k3d cluster create --agents 2 -p 8081:80@loadbalancer --port 8082:30080@agent:0 --k3s-arg '--disable=traefik@server:0'
kubectl apply --server-side -f https://github.com/envoyproxy/gateway/releases/latest/download/install.yaml
kubectl -n envoy-gateway-system rollout status deployment/envoy-gateway --timeout=180s
kubectl apply -f ../k3d/gatewayclass.yaml
```

Every Gateway gets its own load balancer Service, and in k3d each port of the load balancer can be used by only one of them. The production Gateway uses port 80, which k3d maps to `localhost:8081`, so no other Gateway on port 80 (for example `exercises-gateway`) can run at the same time. The staging Gateway uses port 8000 to avoid the conflict.

Install Argo CD and set the repository secrets `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` as described in `../log_output/README.md`.

On Windows with WSL, WinNAT reserves ranges of ports, which change after a restart. A reserved port cannot be used by k3d or by a port-forward. Check the ranges with `netsh interface ipv4 show excludedportrange protocol=tcp` in PowerShell. If a port in use is reserved, run `net stop winnat` and then `net start winnat` as an administrator, before Docker Desktop is started.

### Namespaces, Secrets and NATS

From the root of the repository, create both namespaces and their Secrets. `read -rs` reads a value without showing it and without saving it in the shell history:

```bash
kubectl create namespace staging
kubectl create namespace production
read -rsp "Password: " PW && echo && kubectl create secret generic postgres-secret -n staging --from-literal=POSTGRES_PASSWORD="$PW" && unset PW
read -rsp "Password: " PW && echo && kubectl create secret generic postgres-secret -n production --from-literal=POSTGRES_PASSWORD="$PW" && unset PW
read -rsp "URL: " URL && echo && kubectl create secret generic broadcaster-secret -n production --from-literal=GENERIC_URL="$URL" && unset URL
```

Create the Secret `storage-sa-key` in `production` as described in `../todo_backend/README.md`.

Install NATS in both namespaces. The release name `nats` gives the Service `nats` in each namespace, which the backend and the broadcaster use:

```bash
helm repo add nats https://nats-io.github.io/k8s/helm/charts/
helm repo update
helm install nats nats/nats -n staging
helm install nats nats/nats -n production
```

NATS is not part of the Kustomize configuration; it is installed separately with its Helm chart. See `../broadcaster/README.md` for the broadcaster.

### Applications

Staging follows `main`, so its Application can be created right away:

```bash
kubectl apply -f argocd/staging-application.yaml
```

The production Application follows the branch `production`, which is created by the first release. Push a tag first, wait for the production workflow, and then create the Application:

```bash
git tag <version> && git push origin <version>
gh run watch
kubectl apply -f argocd/production-application.yaml
kubectl get application -n argocd
```

Both Applications should become `Synced` and `Healthy`. Production is then at `http://localhost:8081/`.

Staging is reached through the Service that Envoy Gateway creates for the staging Gateway, in the namespace `envoy-gateway-system`. Find its name and forward a local port to it (in WSL, `--address 0.0.0.0` lets the browser in Windows connect):

```bash
kubectl get svc -n envoy-gateway-system -l gateway.envoyproxy.io/owning-gateway-namespace=staging
kubectl port-forward --address 0.0.0.0 -n envoy-gateway-system svc/<name> 9090:8000
```

Then open `http://localhost:9090/`. The port-forward goes to the Gateway and not to `todo-app-svc`, because the page sends `/todos` to its own address, and only the Gateway routes it to the backend.

### Test GitOps

- Change the page in `todo_app/main.py`, then commit and push to `main`. The staging workflow releases new images, and Argo CD updates staging. Production keeps its images.
- Push a tag. The production workflow releases the tagged commit, and Argo CD updates production.
- Create a todo and mark it as done in each environment. The chat service receives two messages from production, and none from staging, where the broadcaster logs them as `message_logged`.
- Check the backup CronJob: it exists only in production.

```bash
kubectl get deploy -n staging -o custom-columns='NAME:.metadata.name,IMAGE:.spec.template.spec.containers[*].image'
kubectl get deploy -n production -o custom-columns='NAME:.metadata.name,IMAGE:.spec.template.spec.containers[*].image'
kubectl get cronjob -n staging
kubectl get cronjob -n production
```

### Remove the project

Delete the Applications first; otherwise `selfHeal` would recreate the resources. Then uninstall NATS and delete the namespaces, which also deletes the Secrets and the databases:

```bash
kubectl delete application staging production -n argocd
helm uninstall nats -n staging
helm uninstall nats -n production
kubectl delete namespace staging production
```

## Deploy to GKE

The GKE overlay is deployed by the workflow `.github/workflows/main.yaml` ("Release the project"). It is currently disabled; enable it with:

```bash
gh workflow enable main.yaml
```

The workflow runs on every push to any branch that changes the project, independently of the GitOps workflows. It uses only `overlays/gke` and the namespace of the branch, so it never deploys to the k3d environments. It builds the images, pushes them to Google Artifact Registry, and in `overlays/gke`:

- `kustomize edit set namespace` chooses the namespace: `project` for `main`, otherwise the name of the branch,
- `kustomize edit remove resource backup-cronjob.yaml` leaves out the database backup for branches other than `main`,
- `kustomize edit set image` replaces the images with the new ones,

and then applies the result. These edits are made only on the runner. The workflow also creates the namespace and the Secret `postgres-secret` from the GitHub secret `POSTGRES_PASSWORD`.

The workflow `.github/workflows/delete-environment.yaml` deletes the namespace of a branch when the branch is deleted. Protected namespaces (`main`, `project`, `exercises`, `default`, `kube-*`, `gke-*`, `gmp-*`) are never deleted.

Both workflows authenticate to Google Cloud with Workload Identity Federation, without stored keys, and use the GitHub environment `GKE_PROJECT` with the secrets `GKE_PROJECT`, `SERVICE_ACCOUNT`, `WORKLOAD_IDENTITY_PROVIDER` and `POSTGRES_PASSWORD`.

Before the first run, create a GKE cluster with the Gateway API enabled (`--gateway-api=standard`) and the Docker repository `my-repository` in Artifact Registry (`asia-east1`). The database backup also needs the Secret `storage-sa-key`; see `../todo_backend/README.md`.

### Clean up GKE

Delete every environment and wait until the namespaces are gone, so that the load balancers and the persistent disks are removed, then delete the cluster:

```bash
kubectl get namespaces
kubectl delete namespace <namespace>
gcloud container clusters delete <cluster-name> --zone=<zone>
gcloud compute disks list
```

## Build the image

The images deployed to k3d are built by the staging and production workflows; see [GitOps](#gitops). To build the image locally for testing:

```bash
docker build -t patrick11211/todo-app:local .
```

## Run locally

Start the todo backend first (see `../todo_backend/README.md`), then:

```bash
PORT=8080 TODO_BACKEND_URL=http://localhost:3000/todos TODO_BACKEND_READY_URL=http://localhost:3000/ready \
  TODO_POST_URL=http://localhost:3000/todos TODO_MAX_LENGTH=140 IMAGE_DIR=/tmp/todo-images \
  IMAGE_URL=https://picsum.photos/1200 CACHE_SECONDS=600 python main.py
```

```bash
curl localhost:8080/ready
curl -i localhost:8080/healthz
curl -i -X POST localhost:8080/break
curl -i localhost:8080/healthz
```

The last command responds with status 500, because the app has been broken. Locally there is no liveness probe, so restart the program to make it healthy again.

Locally the page and the backend run on different ports, so they are different origins for the browser. The browser does not allow the page to send a PUT request to another origin unless the backend allows it with CORS headers, which it does not send. The "Mark done" button therefore works only through the Gateway, where both are on the same address. Locally, a todo can be marked as done with `curl -X PUT localhost:3000/todos/<id>`.