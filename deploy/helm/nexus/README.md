# Nexus Helm chart

Deploys the API, the durable job workers, the model gateway and the web
client. Workers scale on queued and running jobs through
[KEDA](https://keda.sh), from zero when idle up to `worker.keda.maxReplicas`.

| Component | Runs | Notes |
| --- | --- | --- |
| `api` | `uvicorn app.main:app` | By default, dedicated workers handle background jobs. Readiness is `/ready` (database and Redis). |
| `worker` | `python -m app.services.jobs` | One job at a time per pod. Scaled by a KEDA `ScaledObject` with a `postgresql` trigger. |
| `migrate` | `alembic upgrade head` | One Job per release revision. API and worker pods wait in an init container until the schema is at head. |
| `gateway` | `python -m gateway` | Ready only while a model backend is in rotation. Backends are set in `gateway.backends`. |
| `web` | `npm start` | `NEXT_PUBLIC_API_URL` is baked in when the image is built. |

PostgreSQL with pgvector and Redis are external: set `database.url` and
`redis.url`, or `secrets.existingSecret`. `dev.postgres` and `dev.redis` run
throwaway in-cluster copies on `emptyDir` for kind and CI only.

## Gateway credentials

Set `secrets.extra.GATEWAY_API_KEY` or add `GATEWAY_API_KEY` to the Secret
named by `secrets.existingSecret`. The API and gateway share this bearer
token. An absent or empty key disables gateway authentication. After rotating
an existing Secret, restart the API, worker and gateway pods to reload it.

The chart stores `gateway.backends` as JSON under `GATEWAY_BACKENDS` in a
separate gateway Secret. Backend `api_key` values stay out of Deployment
specs. Protect values files and rendered Secret manifests containing keys.

## How workers scale

With `worker.enabled=true`, the API sets `JOB_WORKERS=0`. With
`worker.enabled=false`, each Uvicorn process runs `api.jobWorkers`
in-process job workers (default `2`). The total scales with both
`api.replicas` and `api.uvicornWorkers`.


KEDA polls this every `pollingInterval` seconds:

```sql
SELECT count(*) FROM jobs
WHERE (state = 'queued' AND available_at <= now()) OR state = 'running'
```

It wants `ceil(count / jobsPerWorker)` workers, between `minReplicas` and
`maxReplicas`. It wakes the first worker when the count leaves zero and
returns to zero `cooldownPeriod` seconds after it reaches zero again. Jobs
waiting out a retry delay are not counted; jobs whose lease expired are,
since they are work a worker has to reclaim.

KEDA's operator runs in its own namespace, so the connection string it gets
(`KEDA_POSTGRES_CONNECTION` in the Secret) must use a hostname that resolves
from there. With `dev.postgres` the chart uses the fully qualified service
name. With an external database, put a reachable host in `database.url` and
set `database.kedaSslMode`.

## Local cluster (kind)

```bash
kind create cluster --name nexus
helm repo add kedacore https://kedacore.github.io/charts
helm install keda kedacore/keda -n keda --create-namespace --wait

docker build -t nexus-api:dev -f apps/api/Dockerfile .
docker build -t nexus-gateway:dev -f apps/gateway/Dockerfile .
# `kind load docker-image` can fail with "content digest not found" on Docker's
# containerd image store; loading an archive works:
for i in nexus-api:dev nexus-gateway:dev; do
  docker save "$i" -o /tmp/img.tar && kind load image-archive /tmp/img.tar --name nexus
done

helm install nexus deploy/helm/nexus -f deploy/helm/nexus/ci/kind-values.yaml
kubectl get scaledobject nexus-nexus-worker   # READY True once KEDA reaches Postgres
```

The gateway in `ci/kind-values.yaml` points at Ollama on the host, which a
kind node usually cannot reach, so it stays not-ready unless you give it a
reachable backend. Everything else works without one.

## Measured on kind

100 ingest jobs through `POST /api/v1/jobs/ingest` (8 concurrent uploads,
about 330 KB each), `maxReplicas: 4`, `jobsPerWorker: 1`, `cooldownPeriod: 30`
([raw samples](../../../docs/evidence/k8s/keda-burst.json)):

| | |
| --- | --- |
| All 100 uploads accepted | 5.3 s, no retries |
| First worker ready | ~13 s after the first upload |
| 4 workers ready | ~22 s |
| Queue drained | ~270 s, 100 of 100 jobs completed |
| Back to zero workers | ~30 s after the queue emptied |

This run also found a bug that took the API offline: see
[docs/EVIDENCE.md](../../../docs/EVIDENCE.md#kubernetes-and-keda).

## Validation

CI (`.github/workflows/helm.yml`) runs `helm lint --strict`, renders the kind
and a production-shaped configuration, and validates both with kubeconform
against Kubernetes 1.30 and the KEDA CRD schemas.
