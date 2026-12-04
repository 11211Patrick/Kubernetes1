# Todo app

The frontend of the project. It renders the todo page on the server, shows a random image and sends new todos to the todo backend with an HTML form.

The project runs in the namespace `project` in Google Kubernetes Engine (GKE). It is deployed automatically with GitHub Actions and Kustomize.

## Endpoints

- `/`: the todo page. The todos are fetched from the todo backend when the page is rendered.
- `/image`: the cached random image.
- `/healthz`: responds with `ok` and status 200. Used as the health check of the GKE load balancer. It does not call the backend.
- `/shutdown`: stops the server, used to test that the image survives a container restart.

## Image cache

The image is downloaded from `IMAGE_URL` and stored in `IMAGE_DIR`, which is on a persistent volume.
The same image is served for `CACHE_SECONDS`. After that, the old image is still served once while a new one is downloaded in the background.

## Configuration

The ConfigMap `todo-app-config` (`manifests/configmap.yaml`) is passed to the container with `envFrom`:

- `PORT`: HTTP port (8080)
- `TODO_BACKEND_URL`: URL used inside the cluster to fetch the todos (`http://todo-backend-svc:2345/todos`)
- `TODO_POST_URL`: the `action` of the form in the browser (`/todos`)
- `TODO_MAX_LENGTH`: maximum length of a todo in the form (140)
- `IMAGE_DIR`: directory of the cached image
- `IMAGE_URL`: source of the random image
- `CACHE_SECONDS`: how long an image is shown (600)

All variables are required. The application stops at startup if one is missing.

## Storage

The PersistentVolumeClaim `app-claim` (`manifests/persistentvolumeclaim.yaml`) has no `storageClassName`, so GKE creates a persistent disk from the default StorageClass.

The disk is `ReadWriteOnce` and can be attached to only one node at a time.
With the default `RollingUpdate` strategy, the new pod is started before the old one is stopped. If the new pod is scheduled on another node, it cannot attach the disk and the rollout gets stuck.
The deployment therefore uses the `Recreate` strategy: the old pod is stopped before the new one starts. This causes a short downtime on every deployment.

## Gateway API

| Resource | File | Purpose |
|---|---|---|
| Gateway `project-gateway` | `manifests/gateway.yaml` | Entry point of the project: a Google Cloud external Application Load Balancer on port 80 |
| HTTPRoute `todo-app-route` | `manifests/httproute.yaml` | `/` → `todo-app-svc:2345` |
| HTTPRoute `todo-backend-route` | `../todo_backend/manifests/httproute.yaml` | `/todos` → `todo-backend-svc:2345` |
| HealthCheckPolicy `todo-app-healthcheck` | `manifests/healthcheckpolicy.yaml` | Health check of `todo-app-svc` on `/healthz`, port 8080 |

The longer path `/todos` takes precedence, so the form posts go to the backend and all other paths go to the todo app.

`todo-app-svc` is a `ClusterIP` Service on port 2345 (target port 8080). The GKE Gateway sends traffic directly to the pods.

These manifests target GKE. To run the project in a local k3d cluster with Ingress, use the version tagged `2.10`.

## Automatic deployment

The workflow `.github/workflows/main.yaml` runs on every push to `main` that changes the project: `todo_app/`, `todo_backend/`, `todo_cronjob/`, `namespaces/project.yaml`, `kustomization.yaml` or the workflow itself.

It:

1. authenticates to Google Cloud with Workload Identity Federation and gets the credentials of the GKE cluster,
2. builds the images of the todo app and the todo backend, tagged `<branch>-<commit SHA>`,
3. pushes them to the Docker repository `my-repository` in Google Artifact Registry (`asia-east1-docker.pkg.dev`),
4. replaces the images `patrick11211/todo-app` and `patrick11211/todo-backend` in `kustomization.yaml` with the new ones using `kustomize edit set image` (only on the runner; the file in the repository is not changed),
5. applies the result to the cluster and waits until both deployments are rolled out.

Every commit gets a unique image tag, so every push changes the deployments, and the running version can be traced back to a commit:

```bash
kubectl get deployments -n project -o wide
```

### Authentication without stored keys

No service account key is stored in GitHub. Instead:

- The Google Cloud service account `github-actions-sa` has the roles `roles/artifactregistry.writer` (push images) and `roles/container.admin` (deploy to the cluster).
- The Workload Identity Pool `github-pool` has the OIDC provider `github-provider`, which trusts tokens issued by GitHub Actions and accepts only the repository `11211Patrick/Kubernetes1`.
- The repository is allowed to impersonate the service account with `roles/iam.workloadIdentityUser`.

On every run, GitHub issues a short-lived token for the workflow (`permissions: id-token: write`), and Google Cloud exchanges it for a short-lived token of the service account.

The job uses the GitHub environment `GKE_PROJECT`, which contains these secrets:

| Secret | Content |
|---|---|
| `GKE_PROJECT` | Google Cloud project ID |
| `SERVICE_ACCOUNT` | `github-actions-sa@<project-id>.iam.gserviceaccount.com` |
| `WORKLOAD_IDENTITY_PROVIDER` | `projects/<project-number>/locations/global/workloadIdentityPools/github-pool/providers/github-provider` |

### One-time setup of the cluster

The workflow deploys to an existing cluster. Before the first run, create the cluster with the Gateway API enabled (`--gateway-api=standard`), then create the namespace and the database Secret, which is not stored in the repository:

```bash
gcloud container clusters get-credentials <cluster-name> --zone=<zone>
kubectl apply -f namespaces/project.yaml
kubectl create secret generic postgres-secret -n project --from-literal=POSTGRES_PASSWORD=<your-password>
```

If a pod cannot pull its image from Artifact Registry, give the default compute service account of the nodes the role `roles/artifactregistry.reader`.

## Manual deployment with Kustomize

The project can also be deployed by hand from the root of the repository with `kustomization.yaml`, which lists the manifests of the todo app, the todo backend, the wiki todo CronJob and the namespace:

```bash
kubectl config current-context
kubectl kustomize .
kubectl apply -k .
```

`kubectl kustomize .` only prints the resulting YAML, so the configuration can be checked before it is applied.
A manual deployment uses the image tags in `kustomization.yaml` (the Docker Hub images `patrick11211/todo-app` and `patrick11211/todo-backend`).

### Clean up

```bash
kubectl delete -k .
kubectl get namespace project
```

Wait until the namespace is gone, so that the load balancer and the persistent disks are removed, then delete the cluster and check that no disks are left:

```bash
gcloud container clusters delete <cluster-name> --zone=<zone>
gcloud compute disks list
```

Without a cluster, the workflow fails at the step that gets the cluster credentials. It can be disabled meanwhile:

```bash
gh workflow disable "Release the project"
```

Artifact Registry is not free. Delete the Docker repository when it is no longer needed:

```bash
gcloud artifacts repositories delete my-repository --location=asia-east1
```

## Run locally

Start the todo backend first (see `../todo_backend/README.md`), then:

```bash
PORT=8080 TODO_BACKEND_URL=http://localhost:3000/todos TODO_POST_URL=http://localhost:3000/todos \
  TODO_MAX_LENGTH=140 IMAGE_DIR=/tmp/todo-images IMAGE_URL=https://picsum.photos/1200 CACHE_SECONDS=600 \
  python main.py
```

Open `http://localhost:8080/`.