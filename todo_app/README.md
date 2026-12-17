# Todo app

The frontend of the project. It renders the todo page on the server, shows a random image, sends new todos to the todo backend with an HTML form, and lets the user mark todos as done.

The project runs in two environments in a local k3d cluster, `staging` and `production`, deployed with GitOps by Argo CD. Every commit to `main` is deployed to staging, and every tag to production.

The code and the configuration are in separate repositories. This repository contains the code and the workflows that build the images. The Kubernetes configuration is in [Kubernetes1-config](https://github.com/11211Patrick/Kubernetes1-config); the manifests of the todo app are in its directory `base/todo-app`. See [Configuration repository](#configuration-repository).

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

The deployment (`base/todo-app/deployment.yaml` in Kubernetes1-config) has two probes:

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

The ConfigMap `todo-app-config` (`base/todo-app/configmap.yaml` in Kubernetes1-config) is passed to the container with `envFrom`:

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

The PersistentVolumeClaim `app-claim` (`base/todo-app/persistentvolumeclaim.yaml` in Kubernetes1-config) has no `storageClassName`, so the default StorageClass of the cluster is used (`local-path` in k3d, a persistent disk in GKE).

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
| CronJob `todo-backup-cronjob` (production) | `dump` (init container) | 10m | 32Mi | 200m | 256Mi |
| CronJob `todo-backup-cronjob` (production) | `upload` | 50m | 128Mi | 500m | 512Mi |

- CPU requests are 10m: a smaller request would get almost no CPU time when the node is busy.
- Memory requests are the idle usage rounded up. CPU limits are about four to five times the measured peak, because exceeding them only slows the container down.
- Memory limits are at least twice the measured peak. Postgres gets 256Mi, because its shared buffer cache defaults to 128 MB and fills up as the data grows.
- The CronJob containers run only for seconds; they were verified by running each job manually.

## Configuration repository

The Kubernetes configuration of the project is in the repository [Kubernetes1-config](https://github.com/11211Patrick/Kubernetes1-config): the manifests of every component under `base`, the overlays `staging`, `production` and `gke`, and the Argo CD Applications. Argo CD reads only that repository. Its README describes the environments, the manual setup, how to deploy to k3d and how to change the configuration.

This repository contains the code and the workflows that build the images:

```text
commit to main → staging workflow builds the images, tagged with the commit SHA → commits the new tags in overlays/staging of Kubernetes1-config → Argo CD syncs staging
```

```text
push a tag → production workflow builds the images of the tagged commit, tagged with the tag name → commits the new tags in overlays/production of Kubernetes1-config → Argo CD syncs production
```

## Release workflows

`.github/workflows/project-staging.yaml` runs on a push to `main` that changes `todo_app/`, `todo_backend/` or `broadcaster/`, or the workflow itself. README files and images (`*.png`) in those directories are excluded with `!` patterns, which override the patterns above them. `.github/workflows/project-production.yaml` runs when any tag is pushed, and builds the code of the tagged commit.

Both workflows:

1. log in to Docker Hub with the repository secrets `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN`
2. build and push `patrick11211/todo-app`, `patrick11211/todo-backend` and `patrick11211/broadcaster`, tagged with the commit SHA (staging) or the name of the tag (production)
3. check out Kubernetes1-config into the directory `config` with the deploy key in the secret `CONFIG_REPO_DEPLOY_KEY`
4. run `kustomize edit set image` in `config/overlays/staging` or `config/overlays/production`
5. commit the overlay as `github-actions` with `EndBug/add-and-commit` and push it to `main` of Kubernetes1-config

All three images are rebuilt on every release, so their tags are always the same, and all three Deployments roll out even if only one of them changed. The CronJobs use public images and need no build.

The `GITHUB_TOKEN` of a workflow can only access its own repository, so the workflows push to Kubernetes1-config with a deploy key. The deploy key has write access to Kubernetes1-config only. The `GITHUB_TOKEN` is used only to check out this repository, so the workflows have `permissions: contents: read`; they never write here.

Both workflows push to `main` of Kubernetes1-config. If both run at the same time, the one that pushes second would be rejected, so both pull with `--rebase --autostash` before pushing (the `pull` input of add-and-commit). They change different files, so the rebase has no conflicts. Each workflow has its own `concurrency` group, so that the same workflow never runs twice at the same time. A shared group is not used, because GitHub cancels a pending run when a newer one joins the same group, and a release of the other workflow could be lost.

Commits that do not change the code of the project, such as this README, do not run the staging workflow, and change nothing in the cluster. Every change to what runs in the cluster is a commit in Kubernetes1-config.

The history of the production releases is kept in the tags of this repository: each tag is one release, and it points to the exact code that was deployed.

## Google Kubernetes Engine

In part 3 of the course, the project was deployed to Google Kubernetes Engine (GKE) by the workflows `main.yaml` and `delete-environment.yaml`, with a namespace for every branch. The configuration is kept in `overlays/gke` of Kubernetes1-config. The workflows were removed in exercise 4.10; they are kept in the tags `3.6` to `3.8`.

### Clean up GKE

Delete every environment and wait until the namespaces are gone, so that the load balancers and the persistent disks are removed, then delete the cluster:

```bash
kubectl get namespaces
kubectl delete namespace <namespace>
gcloud container clusters delete <cluster-name> --zone=<zone>
gcloud compute disks list
```

## Build the image

The images deployed to k3d are built by the staging and production workflows; see [Release workflows](#release-workflows). To build the image locally for testing:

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