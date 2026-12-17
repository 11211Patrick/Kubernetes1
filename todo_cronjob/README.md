# Todo CronJob

A CronJob that creates a new todo every hour: `Read <URL>`, where `<URL>` is a random Wikipedia article.

The CronJob runs in both environments, the namespaces `staging` and `production`. It does not need its own image; it uses `curlimages/curl` and runs a short shell script. Its Kubernetes manifests are in the repository [Kubernetes1-config](https://github.com/11211Patrick/Kubernetes1-config), in the directory `base/todo-cronjob`.

## How it works

1. `https://en.wikipedia.org/wiki/Special:Random` responds with a redirect to a random article.
   The script reads the target URL from the `Location` header without following the redirect.
2. The script sends `POST /todos` with the form field `todo=Read <URL>` to the todo-backend inside the namespace,
   in the same format as the form in the todo-app.

The script exits with an error if no redirect URL is received or if the todo-backend rejects the todo,
so failed runs are visible in the Job status and logs.

## Configuration

The ConfigMap `wiki-todo-config` (`base/todo-cronjob/configmap.yaml` in Kubernetes1-config) is passed to the container with `envFrom`:

| Variable | Description | Value |
|---|---|---|
| `WIKI_RANDOM_URL` | URL that redirects to a random article | `https://en.wikipedia.org/wiki/Special:Random` |
| `TODO_BACKEND_URL` | URL for creating todos inside the cluster | `http://todo-backend-svc:2345/todos` |
| `USER_AGENT` | User-Agent sent to Wikipedia | `todo-cronjob/1.0 (DevOps with Kubernetes exercise)` |

## Schedule

`0 * * * *`: at minute 0 of every hour.

- `concurrencyPolicy: Forbid`: a new run does not start while the previous one is still running.
- The last 3 successful and 3 failed Jobs are kept for inspection.

## Try the redirect locally

```bash
curl -sI https://en.wikipedia.org/wiki/Special:Random | grep -i location
```

## Deploy to Kubernetes

The CronJob is part of both overlays of Kubernetes1-config, so Argo CD deploys it with the rest of each environment; see the README of Kubernetes1-config.

```bash
kubectl get cronjob -n staging
kubectl get cronjob -n production
```

## Run once without waiting

```bash
kubectl create job --from=cronjob/wiki-todo-cronjob wiki-todo-manual -n production
kubectl get jobs -n production
kubectl logs job/wiki-todo-manual -n production
kubectl delete job wiki-todo-manual -n production
```

The new todo appears in production at http://localhost:8081. The Job is not in the configuration repository, so Argo CD does not manage it; delete it afterwards.