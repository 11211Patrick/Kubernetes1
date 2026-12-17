# Namespaces

| Namespace | Contents |
|---|---|
| `exercises` | Applications of the exercises: Log output, Ping-pong and its Postgres database |

The project runs in the namespaces `staging` and `production`. They are created by hand, together with their Secrets, as described in the README of [Kubernetes1-config](https://github.com/11211Patrick/Kubernetes1-config), the repository of the configuration of the project.

Every namespace has its own Postgres database and Secret `postgres-secret`.
Names only need to be unique within a namespace, so they do not conflict.

## Create

```bash
kubectl apply -f .
```

## Verify

```bash
kubectl get namespaces
```