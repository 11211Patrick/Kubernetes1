# Namespaces

| Namespace | Contents |
|---|---|
| `exercises` | Applications of the exercises: Log output, Ping-pong and its Postgres database |
| `project` | The project: todo-app, todo-backend and its Postgres database, and the claim `app-claim` |

Both namespaces have their own Postgres database and Secret `postgres-secret`.
Names only need to be unique within a namespace, so they do not conflict.

## Create

```bash
kubectl apply -f .
```

## Verify

```bash
kubectl get namespaces
```