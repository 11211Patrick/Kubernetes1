# Todo app

The frontend of the project. It renders the todo page on the server, shows a random image and sends new todos to the todo backend with an HTML form.

The project runs in the namespace `project` in Google Kubernetes Engine (GKE) and is deployed with Kustomize.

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
The deployment therefore uses the `Recreate` strategy: the old pod is stopped before the new one starts, so that the new pod can attach the disk even if it is scheduled on another node.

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

## Deploy with Kustomize

The project is deployed with `kustomization.yaml` in the root of the repository.
It lists the manifests of the todo app, the todo backend, the wiki todo CronJob and the namespace, and sets the image tags of the todo app and the todo backend with the `images` field.

The cluster must have the Gateway API enabled (`--gateway-api=standard`). From the root of the repository:

```bash
kubectl config current-context
kubectl kustomize .
kubectl apply -f namespaces/project.yaml
kubectl create secret generic postgres-secret -n project --from-literal=POSTGRES_PASSWORD=<your-password>
kubectl apply -k .
```

`kubectl kustomize .` only prints the resulting YAML, so the configuration can be checked before it is applied.
The Secret is not stored in the repository, so it is created separately.

Wait until the Gateway has an address, then open `http://<ADDRESS>/`:

```bash
kubectl get gateway -n project --watch
```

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

## Build and push the image

```bash
docker build -t patrick11211/todo-app:3.5 .
docker push patrick11211/todo-app:3.5
```

## Run locally

Start the todo backend first (see `../todo_backend/README.md`), then:

```bash
PORT=8080 TODO_BACKEND_URL=http://localhost:3000/todos TODO_POST_URL=http://localhost:3000/todos \
  TODO_MAX_LENGTH=140 IMAGE_DIR=/tmp/todo-images IMAGE_URL=https://picsum.photos/1200 CACHE_SECONDS=600 \
  python main.py
```

Open `http://localhost:8080/`.