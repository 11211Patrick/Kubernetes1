import logging
import os
import sys
import time

from kubernetes import client, config, watch
from kubernetes.client.rest import ApiException

GROUP = "stable.dwk"
VERSION = "v1"
PLURAL = "dummysites"

NGINX_IMAGE = os.environ.get("NGINX_IMAGE", "nginx:1.27-alpine")
CURL_IMAGE = os.environ.get("CURL_IMAGE", "curlimages/curl:8.11.1")
USER_AGENT = os.environ.get("USER_AGENT", "dummysite-controller/1.0 (DevOps with Kubernetes exercise)")
WATCH_TIMEOUT_SECONDS = int(os.environ.get("WATCH_TIMEOUT_SECONDS", "300"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s level=%(levelname)s %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("dummysite-controller")


def load_kubernetes_config():
    # Inside a pod, use its ServiceAccount; outside the cluster, use the local kubeconfig
    try:
        config.load_incluster_config()
        return "in-cluster"
    except config.ConfigException:
        config.load_kube_config()
        return "kubeconfig"


def resource_name(site_name):
    return f"{site_name}-dummysite"


def build_labels(site_name):
    return {
        "app.kubernetes.io/managed-by": "dummysite-controller",
        "dummysite": site_name,
    }


def build_owner_reference(site):
    # The garbage collector deletes the Deployment and the Service when their DummySite is deleted
    return {
        "apiVersion": site["apiVersion"],
        "kind": site["kind"],
        "name": site["metadata"]["name"],
        "uid": site["metadata"]["uid"],
        "controller": True,
    }


def build_deployment(site):
    site_name = site["metadata"]["name"]
    labels = build_labels(site_name)
    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {
            "name": resource_name(site_name),
            "labels": labels,
            "ownerReferences": [build_owner_reference(site)],
        },
        "spec": {
            "replicas": 1,
            "selector": {"matchLabels": labels},
            "template": {
                "metadata": {"labels": labels},
                "spec": {
                    # The init container downloads the page before nginx starts
                    "initContainers": [
                        {
                            "name": "download",
                            "image": CURL_IMAGE,
                            "command": [
                                "curl", "--fail", "--silent", "--show-error", "--location",
                                "--max-time", "30",
                                "--user-agent", USER_AGENT,
                                "--output", "/html/index.html",
                                site["spec"]["website_url"],
                            ],
                            "volumeMounts": [{"name": "html", "mountPath": "/html"}],
                            "resources": {
                                "requests": {"cpu": "10m", "memory": "16Mi"},
                                "limits": {"cpu": "200m", "memory": "64Mi"},
                            },
                        }
                    ],
                    "containers": [
                        {
                            "name": "nginx",
                            "image": NGINX_IMAGE,
                            "ports": [{"containerPort": 80}],
                            "volumeMounts": [
                                {"name": "html", "mountPath": "/usr/share/nginx/html", "readOnly": True}
                            ],
                            "readinessProbe": {"httpGet": {"path": "/", "port": 80}, "periodSeconds": 10},
                            "resources": {
                                "requests": {"cpu": "10m", "memory": "16Mi"},
                                "limits": {"cpu": "100m", "memory": "64Mi"},
                            },
                        }
                    ],
                    "volumes": [{"name": "html", "emptyDir": {}}],
                },
            },
        },
    }


def build_service(site):
    site_name = site["metadata"]["name"]
    labels = build_labels(site_name)
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {
            "name": resource_name(site_name),
            "labels": labels,
            "ownerReferences": [build_owner_reference(site)],
        },
        "spec": {
            "type": "ClusterIP",
            "selector": labels,
            "ports": [{"port": 80, "targetPort": 80}],
        },
    }


def create_if_missing(create, kind, namespace, body):
    name = body["metadata"]["name"]
    try:
        create(namespace=namespace, body=body)
        log.info("event=resource_created kind=%s namespace=%s name=%s", kind, namespace, name)
    except ApiException as e:
        # 409 Conflict: the resource already exists, for example after the controller restarted
        if e.status == 409:
            log.info("event=resource_exists kind=%s namespace=%s name=%s", kind, namespace, name)
        else:
            raise


def reconcile(site, apps, core):
    namespace = site["metadata"]["namespace"]
    name = site["metadata"]["name"]
    log.info("event=reconcile namespace=%s name=%s website_url=%s",
             namespace, name, site["spec"]["website_url"])
    create_if_missing(apps.create_namespaced_deployment, "Deployment", namespace, build_deployment(site))
    create_if_missing(core.create_namespaced_service, "Service", namespace, build_service(site))


def main():
    mode = load_kubernetes_config()
    log.info("event=started config=%s group=%s version=%s plural=%s", mode, GROUP, VERSION, PLURAL)

    custom = client.CustomObjectsApi()
    apps = client.AppsV1Api()
    core = client.CoreV1Api()

    while True:
        try:
            # Every new watch first sends ADDED for every existing DummySite
            stream = watch.Watch().stream(
                custom.list_cluster_custom_object, GROUP, VERSION, PLURAL,
                timeout_seconds=WATCH_TIMEOUT_SECONDS,
            )
            for event in stream:
                site = event["object"]
                metadata = site.get("metadata", {})
                log.info("event=dummysite_%s namespace=%s name=%s",
                         event["type"].lower(), metadata.get("namespace"), metadata.get("name"))
                if event["type"] == "ADDED":
                    try:
                        reconcile(site, apps, core)
                    except ApiException as e:
                        log.warning("event=reconcile_failed namespace=%s name=%s status=%s reason=%s",
                                    metadata.get("namespace"), metadata.get("name"), e.status, e.reason)
            log.info("event=watch_restarted reason=timeout")
        except Exception as e:
            log.warning("event=watch_failed error=%s", e)
            time.sleep(5)


if __name__ == "__main__":
    main()