# DummySite

A custom resource `DummySite` and a controller for it. A DummySite has one property, `website_url`. For every DummySite, the controller creates a Deployment and a Service that serve a copy of the HTML page at that URL.

```text
apply a DummySite → the controller receives ADDED from the Kubernetes API → it creates a Deployment and a Service for the DummySite → the Pod downloads the page and serves it with nginx → open it with a port-forward
```

## Two kinds of Deployments

The system has two different programs, each run by its own Deployment:

| | The controller | A copy of a website |
|---|---|---|
| What it does | Watches DummySites and creates the resources for each new one | Downloads the page and serves it |
| Program | `main.py` in this directory | `curlimages/curl` and `nginx` |
| Deployment | `dummysite-controller`, in the namespace `dummysite` | `<name>-dummysite`, in the namespace of the DummySite |
| Created by | `kubectl apply -f manifests/controller-deployment.yaml` | the controller, from `build_deployment` in `main.py` |
| How many | one per cluster | one per DummySite |

The controller only creates resources; the work is done by the resources it creates. This is the same split as in the built-in controllers: the Deployment controller does not run your program either, it creates ReplicaSets and Pods that run it.

## Files

| File | Contents |
|---|---|
| `manifests/crd.yaml` | The CustomResourceDefinition of `DummySite` |
| `manifests/rbac.yaml` | The namespace `dummysite`, the ServiceAccount, the ClusterRole and the ClusterRoleBinding of the controller |
| `manifests/controller-deployment.yaml` | The Deployment of the controller |
| `examples/example-com.yaml` | A DummySite for `https://example.com/` |
| `examples/wikipedia-kubernetes.yaml` | A DummySite for `https://en.wikipedia.org/wiki/Kubernetes` |
| `main.py`, `requirements.txt`, `Dockerfile` | The controller and its image `patrick11211/dummysite-controller` |

The examples are kept apart from `manifests`, so that `kubectl apply -f manifests/` never sends a DummySite in the same command as the CRD. The API server needs a moment before it accepts a newly defined kind.

## The DummySite resource

```yaml
apiVersion: stable.dwk/v1
kind: DummySite
metadata:
  name: example-com
  namespace: default
spec:
  website_url: https://example.com/
```

The CRD `dummysites.stable.dwk` defines the kind `DummySite` in the API group `stable.dwk`, version `v1`. The name of a CRD must be `<plural>.<group>`, because the API path of the kind is made of the same parts: `/apis/stable.dwk/v1/dummysites`. Two CRDs for the same path would have the same name, so only one can exist.

DummySites are namespaced, and the controller creates the resources of a DummySite in its namespace. The CRD only defines the kind; without the controller, a DummySite is stored and nothing else happens.

The schema of the CRD is checked by the API server before a DummySite is stored:

- `spec` and `spec.website_url` are required.
- `website_url` is a string that starts with `http://` or `https://`, because the controller passes it to curl.

`kubectl get dummysites -A` shows the URL in the column `Website`.

## The controller

`main.py` uses the official Python client `kubernetes`.

1. It loads its configuration: inside a Pod, the token of its ServiceAccount and the address `kubernetes.default.svc`; outside the cluster, the local kubeconfig.
2. It watches DummySites in all namespaces with `list_cluster_custom_object`, which the client turns into the request `GET /apis/stable.dwk/v1/dummysites?watch=true`. The connection stays open, and every change arrives as an event: `ADDED`, `MODIFIED` or `DELETED`.
3. For every `ADDED`, it creates the Deployment and the Service of the DummySite. If one already exists, the API server responds with `409 Conflict`, and the controller logs it and continues.

A new watch first sends `ADDED` for every existing DummySite. The controller therefore also handles DummySites created while it was not running. Creating the resources only when they are missing makes it safe to handle the same DummySite again.

The controller ends the watch every `WATCH_TIMEOUT_SECONDS` (300) and starts a new one. Every DummySite is then handled again, so a Deployment or Service that was deleted by hand is created again within that time.

The resources have an owner reference to their DummySite. When the DummySite is deleted, the garbage collector of Kubernetes deletes them, so the controller does not handle `DELETED`.

One failed DummySite is logged as `reconcile_failed` and does not stop the controller. If the watch fails, for example because the API server is not reachable, the controller waits 5 seconds and starts a new one.

### Resources created for a DummySite

Both resources are named `<name>-dummysite` and have the labels `app.kubernetes.io/managed-by: dummysite-controller` and `dummysite: <name>`.

- Deployment, 1 replica. The Pod has an `emptyDir` volume shared by two containers:
  - The init container `download` (`curlimages/curl`) downloads `website_url` to `/html/index.html`, with a User-Agent that names the controller and a timeout of 30 seconds. The URL is passed to curl as an argument, without a shell. If the download fails, the Pod stays in the init phase and the error is visible with `kubectl describe pod`.
  - The container `nginx` mounts the same volume read-only at `/usr/share/nginx/html`, its web root, and serves `index.html`. A readiness probe requests `/`.
- Service, type `ClusterIP`, port 80.

### Logging

The controller writes logs to stdout. Events: `started` (with `config=in-cluster` or `config=kubeconfig`), `dummysite_added`, `dummysite_modified`, `dummysite_deleted`, `reconcile`, `resource_created`, `resource_exists`, `reconcile_failed`, `watch_restarted` and `watch_failed`.

### Configuration

| Variable | Default |
|---|---|
| `NGINX_IMAGE` | `nginx:1.27-alpine` |
| `CURL_IMAGE` | `curlimages/curl:8.11.1` |
| `USER_AGENT` | `dummysite-controller/1.0 (DevOps with Kubernetes exercise)` |
| `WATCH_TIMEOUT_SECONDS` | `300` |

## Permissions

Inside the cluster, the controller cannot use the kubeconfig of a person. Its Pod uses the ServiceAccount `dummysite-controller`, set with `serviceAccountName` in the Deployment. Kubernetes mounts the token of the ServiceAccount in the container at `/var/run/secrets/kubernetes.io/serviceaccount/token`, and the controller sends it with every request. A new ServiceAccount has no permissions, so the ClusterRole lists every request that the controller makes:

| Request of the controller | Rule in the ClusterRole |
|---|---|
| Watch DummySites in all namespaces | group `stable.dwk`, resource `dummysites`, verbs `get`, `list`, `watch`. A watch is a list that stays open, so it needs both `list` and `watch` |
| Create the Deployment of a DummySite | group `apps`, resource `deployments`, verb `create` |
| Create the Service of a DummySite | the core group `""`, resource `services`, verb `create` |

The controller never updates or deletes anything, so it has no such permissions; the garbage collector deletes the resources. The ClusterRole is granted with a ClusterRoleBinding, because the controller watches every namespace and creates resources in the namespace of each DummySite. It can therefore create Deployments and Services in any namespace.

The image runs the controller as the normal user `controller`, not as root, so a vulnerability in the program cannot change the system files of the container, and has less to start from in an attempt to escape it.

## Build the image

```bash
docker build -t patrick11211/dummysite-controller:5.1 .
docker push patrick11211/dummysite-controller:5.1
```

`requirements.txt` is copied and installed before `main.py`, so that a change to the code does not reinstall the packages. `.dockerignore` keeps the local virtual environment and the manifests out of the build.

## Deploy

From the root of the repository:

1. Apply the CRD, and the role, the account and the binding:

```bash
kubectl apply -f dummysite/manifests/crd.yaml -f dummysite/manifests/rbac.yaml
```

2. Apply the Deployment of the controller:

```bash
kubectl apply -f dummysite/manifests/controller-deployment.yaml
kubectl rollout status deployment/dummysite-controller -n dummysite
kubectl logs deployment/dummysite-controller -n dummysite
```

The log starts with `event=started config=in-cluster`.

3. Apply a DummySite:

```bash
kubectl apply -f dummysite/examples/example-com.yaml
kubectl get deploy,svc,pods -n default -l app.kubernetes.io/managed-by=dummysite-controller
```

Check the permissions of the controller by impersonating its ServiceAccount:

```bash
SA=system:serviceaccount:dummysite:dummysite-controller
kubectl auth can-i watch dummysites.stable.dwk --all-namespaces --as=$SA
kubectl auth can-i create deployments -n default --as=$SA
kubectl auth can-i delete deployments -n default --as=$SA
kubectl auth can-i list secrets -n default --as=$SA
```

The answers are `yes`, `yes`, `no` and `no`.

## Test

Open the copy of `https://example.com/`. In WSL, `--address 0.0.0.0` lets the browser in Windows connect:

```bash
kubectl port-forward --address 0.0.0.0 svc/example-com-dummysite -n default 9095:80
```

`http://localhost:9095/` shows the page "Example Domain".

A DummySite for `https://en.wikipedia.org/wiki/Kubernetes` shows the text and the links of the article, but its styles are broken. The CSS and some images use relative paths, so the browser requests them from the copy, which has only the HTML.

Deleting a DummySite deletes its Deployment and Service:

```bash
kubectl delete -f dummysite/examples/example-com.yaml
kubectl get deploy,svc -n default -l app.kubernetes.io/managed-by=dummysite-controller
```

Restarting the controller creates nothing twice; the log shows `resource_exists` for the existing resources:

```bash
kubectl rollout restart deployment/dummysite-controller -n dummysite
```

## Limitations

The controller does not have to work in every situation:

- A change to `website_url` is not applied, because only `ADDED` is handled. Delete the DummySite and create it again.
- The page is downloaded when the Pod starts, and again only when the Pod is recreated.
- Only the HTML is copied, not the files that it refers to.
- The name of a DummySite may have at most 53 characters: the name of the Service, `<name>-dummysite`, and the label values are limited to 63.
- The controller has no leader election, so it runs with one replica.

## Run locally

Outside the cluster, the controller uses the local kubeconfig, and with it the permissions of the person who runs it:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

## Clean up

Deleting the CRD deletes every DummySite, and the garbage collector deletes their resources:

```bash
kubectl delete -f dummysite/manifests/controller-deployment.yaml
kubectl delete -f dummysite/manifests/crd.yaml
kubectl delete -f dummysite/manifests/rbac.yaml
```