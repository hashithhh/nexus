# Kubernetes manifests (Phase 1 baseline)

These manifests describe a production-shape deployment for the API and Web
services plus the supporting StatefulSets for Postgres/Redis.

> Phase 1 favors Docker Compose for local dev. These k8s manifests exist so the
> platform is **Kubernetes-ready** from day one. Apply with `kubectl apply -f infra/k8s/`.

## Layout
- `namespace.yml` — `research` namespace
- `configmap.yml` — non-secret runtime config
- `secret.yml` — base64 secret placeholders (replace in real clusters!)
- `api-deployment.yml` / `api-service.yml`
- `web-deployment.yml` / `web-service.yml`
- `ingress.yml` — cluster ingress (paths `/` → web, `/api` → api)
- `postgres-statefulset.yml` — persistent Postgres
- `redis-statefulset.yml` — persistent Redis

## Apply order
```bash
kubectl apply -f infra/k8s/namespace.yml
kubectl apply -f infra/k8s/configmap.yml -f infra/k8s/secret.yml
kubectl apply -f infra/k8s/postgres-statefulset.yml -f infra/k8s/redis-statefulset.yml
kubectl apply -f infra/k8s/api-deployment.yml -f infra/k8s/api-service.yml
kubectl apply -f infra/k8s/web-deployment.yml -f infra/k8s/web-service.yml
kubectl apply -f infra/k8s/ingress.yml
```

> **Security note:** the included `secret.yml` contains placeholder base64
> values only. In a real cluster use sealed-secrets / external-secrets / Vault
> and never commit real secrets to git.
