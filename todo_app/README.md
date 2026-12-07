# Todo app

The frontend of the project. It renders the todo page on the server, shows a random image and sends new todos to the todo backend with an HTML form.

The project runs in Google Kubernetes Engine (GKE). It is deployed automatically with GitHub Actions and Kustomize, and every branch gets its own environment: the branch `main` is deployed to the namespace `project`, and any other branch to a namespace with the same name as the branch. Deleting a branch deletes its environment.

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

The Service names in the configuration are short names, so they are resolved within the namespace of the environment. Every environment uses its own backend and database.

## Storage

The PersistentVolumeClaim `app-claim` (`manifests/persistentvolumeclaim.yaml`) has no `storageClassName`, so GKE creates a persistent disk from the default StorageClass.

The disk is `ReadWriteOnce` and can be attached to only one node at a time.
With the default `RollingUpdate` strategy, the new pod is started before the old one is stopped. If the new pod is scheduled on another node, it cannot attach the disk and the rollout gets stuck.
The deployment therefore uses the `Recreate` strategy: the old pod is stopped before the new one starts. This causes a short downtime on every deployment.

## Resource requests and limits

- **Requests** are used by the scheduler to choose a node, and are reserved for the container on that node. A container may use more than its request when the node has free capacity. When the node is busy, CPU time is shared in proportion to the requests.
- **Limits** are enforced by the kernel. A container that reaches its CPU limit is throttled; a container that uses more memory than its limit may be killed (`OOMKilled`).

### Measurements

Usage was measured with `kubectl top pods -n project --containers`, once when idle and once right after sending 300 requests to the front page:

| Container | Idle CPU | Peak CPU | Idle memory | Peak memory |
|---|---|---|---|---|
| `postgres` | 1m | 59m | 38Mi | 38Mi |
| `todo-app` | 2m | 21m | 20Mi | 20Mi |
| `todo-backend` | 1m | 102m | 25Mi | 25Mi |

CPU usage rises with the load, while the memory usage stays the same.

### Values

| Workload | Container | CPU request | Memory request | CPU limit | Memory limit |
|---|---|---|---|---|---|
| Deployment `todo-app-dep` | `todo-app` | 10m | 32Mi | 100m | 128Mi |
| Deployment `todo-backend-dep` | `todo-backend` | 10m | 32Mi | 400m | 128Mi |
| StatefulSet `postgres-stset` | `postgres` | 10m | 64Mi | 250m | 256Mi |
| CronJob `wiki-todo-cronjob` | `wiki-todo` | 10m | 16Mi | 100m | 64Mi |
| CronJob `todo-backup-cronjob` | `dump` (init container) | 10m | 32Mi | 200m | 256Mi |
| CronJob `todo-backup-cronjob` | `upload` | 50m | 128Mi | 500m | 512Mi |

How the values were chosen:

- **CPU requests** are 10m. The idle usage is 1–2m, but a request that small would get almost no CPU time when the node is busy.
- **Memory requests** are the idle usage rounded up, with extra room for Postgres.
- **CPU limits** are about four to five times the measured peak. Exceeding a CPU limit only slows the container down, so generous limits are cheap.
- **Memory limits** are at least twice the measured peak. For Postgres, the limit must also cover memory that is not visible in a small test: its shared buffer cache defaults to 128 MB and fills up as the data grows. Killing Postgres interrupts the whole application, so it gets 256Mi.
- The CronJob containers run only for seconds and cannot be measured with `kubectl top`. They were verified by running each job manually and checking that it completed without being killed. `gcloud` in the backup upload container is a large Python program, so it gets more memory than the others.

Check the current usage and the requests and limits of a pod:

```bash
kubectl top pods -n project --containers
kubectl describe pod <pod-name> -n project
```

## Gateway API

| Resource | File | Purpose |
|---|---|---|
| Gateway `project-gateway` | `manifests/gateway.yaml` | Entry point of the environment: a Google Cloud external Application Load Balancer on port 80 |
| HTTPRoute `todo-app-route` | `manifests/httproute.yaml` | `/` → `todo-app-svc:2345` |
| HTTPRoute `todo-backend-route` | `../todo_backend/manifests/httproute.yaml` | `/todos` → `todo-backend-svc:2345` |
| HealthCheckPolicy `todo-app-healthcheck` | `manifests/healthcheckpolicy.yaml` | Health check of `todo-app-svc` on `/healthz`, port 8080 |

The longer path `/todos` takes precedence, so the form posts go to the backend and all other paths go to the todo app.

`todo-app-svc` is a `ClusterIP` Service on port 2345 (target port 8080). The GKE Gateway sends traffic directly to the pods.

Every environment has its own Gateway and therefore its own load balancer and IP address:

```bash
kubectl get gateway -n <namespace>
```

These manifests target GKE. To run the project in a local k3d cluster with Ingress, use the version tagged `2.10`.

## Automatic deployment

The workflow `.github/workflows/main.yaml` runs on every push to any branch that changes the project: `todo_app/`, `todo_backend/`, `todo_cronjob/`, `namespaces/project.yaml`, `kustomization.yaml` or the workflow itself. Pushing a tag does not run it.

It:

1. authenticates to Google Cloud with Workload Identity Federation and gets the credentials of the GKE cluster,
2. builds the images of the todo app and the todo backend, tagged `<branch>-<commit SHA>`,
3. pushes them to the Docker repository `my-repository` in Google Artifact Registry (`asia-east1-docker.pkg.dev`),
4. chooses the namespace: `project` for the branch `main`, otherwise the name of the branch,
5. creates the namespace and the Secret `postgres-secret` in it if they do not exist yet,
6. modifies `kustomization.yaml` on the runner (the file in the repository is not changed) with `kustomize edit`:
   - `set namespace` puts every resource, including the Namespace object itself, into the chosen namespace,
   - for branches other than `main`, `remove resource` leaves out the database backup CronJob,
   - `set image` replaces the images with the new ones,
7. applies the result to the cluster and waits until both deployments are rolled out.

The workflow assumes that branch names are valid namespace names.

## Automatic deletion of environments

The workflow `.github/workflows/delete-environment.yaml` runs when a branch is deleted from GitHub. It deletes the namespace with the same name as the branch. Deleting the namespace deletes everything in it, including the Gateway with its load balancer and the persistent disks of the PersistentVolumeClaims.

Details:

- The workflow is triggered by the `delete` event. For this event, `github.ref_name` is the default branch, so the name of the deleted branch is read from `github.event.ref`.
- The `delete` event also fires when a tag is deleted; the job runs only when `github.event.ref_type` is `branch`.
- GitHub runs this event only with the workflow file on the default branch, so the workflow must be on `main`.
- Protected namespaces are never deleted: `main`, `project`, `exercises`, `default` and the system namespaces `kube-*`, `gke-*` and `gmp-*`. For these names the workflow fails on purpose, so that the attempt is visible.
- `--ignore-not-found` lets the workflow succeed when the branch never had an environment.

Wait until the deployment of a branch has finished before deleting the branch. Otherwise the running deployment may create the namespace again after it has been deleted.

### Branch environments

A new branch creates a new, independent environment with its own database, which starts empty. To test a change in its own environment:

```bash
git switch -c featx
# make the change and commit it
git push -u origin featx
kubectl get gateway -n featx
```

Deleting the branch from GitHub removes the environment:

```bash
git push origin --delete featx
gh run list --workflow=delete-environment.yaml
kubectl get namespace featx
```

Deleting only the local branch (`git branch -D featx`) does not trigger the workflow.

### Authentication without stored keys

No service account key is stored in GitHub. Instead:

- The Google Cloud service account `github-actions-sa` has the roles `roles/artifactregistry.writer` (push images) and `roles/container.admin` (deploy to the cluster and delete namespaces).
- The Workload Identity Pool `github-pool` has the OIDC provider `github-provider`, which trusts tokens issued by GitHub Actions and accepts only the repository `11211Patrick/Kubernetes1`.
- The repository is allowed to impersonate the service account with `roles/iam.workloadIdentityUser`.

On every run, GitHub issues a short-lived token for the workflow (`permissions: id-token: write`), and Google Cloud exchanges it for a short-lived token of the service account.

Both workflows use the GitHub environment `GKE_PROJECT`, which contains these secrets:

| Secret | Content |
|---|---|
| `GKE_PROJECT` | Google Cloud project ID |
| `SERVICE_ACCOUNT` | `github-actions-sa@<project-id>.iam.gserviceaccount.com` |
| `WORKLOAD_IDENTITY_PROVIDER` | `projects/<project-number>/locations/global/workloadIdentityPools/github-pool/providers/github-provider` |
| `POSTGRES_PASSWORD` | Password of the Postgres databases, used to create `postgres-secret` in every environment |

`POSTGRES_PASSWORD` must match the password the database in `project` was initialized with, because Postgres reads `POSTGRES_PASSWORD` only when the data directory is created.

### One-time setup of the cluster

The workflows work with an existing cluster. Create the cluster with the Gateway API enabled (`--gateway-api=standard`).

The database backup in `project` also needs the Secret `storage-sa-key`, which is created by hand; see `../todo_backend/README.md`.

If a pod cannot pull its image from Artifact Registry, give the default compute service account of the nodes the role `roles/artifactregistry.reader`.

## Manual deployment with Kustomize

The project can also be deployed by hand to the namespace `project` from the root of the repository with `kustomization.yaml`, which lists the manifests of the todo app, the todo backend, the CronJobs and the namespace:

```bash
kubectl config current-context
kubectl kustomize .
kubectl apply -f namespaces/project.yaml
kubectl create secret generic postgres-secret -n project --from-literal=POSTGRES_PASSWORD=<your-password>
kubectl apply -k .
```

`kubectl kustomize .` only prints the resulting YAML, so the configuration can be checked before it is applied. `kubectl kustomize . | kubectl apply --dry-run=server -f -` additionally lets the cluster validate it without changing anything.
A manual deployment uses the image tags in `kustomization.yaml` (the Docker Hub images `patrick11211/todo-app` and `patrick11211/todo-backend`).

### Clean up

Delete every environment, including `project`, and wait until the namespaces are gone, so that the load balancers and the persistent disks are removed:

```bash
kubectl get namespaces
kubectl delete namespace <namespace>
```

Then delete the cluster and check that no disks are left:

```bash
gcloud container clusters delete <cluster-name> --zone=<zone>
gcloud compute disks list
```

Without a cluster, the workflows fail at the step that gets the cluster credentials. They can be disabled meanwhile:

```bash
gh workflow disable "Release the project"
gh workflow disable "Delete the environment of a branch"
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