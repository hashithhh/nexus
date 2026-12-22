{{- define "nexus.fullname" -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "nexus.labels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version }}
{{- end -}}

{{- define "nexus.selector" -}}
app.kubernetes.io/name: {{ .root.Chart.Name }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{- define "nexus.image" -}}
{{- printf "%s:%s" .repository .tag -}}
{{- end -}}

{{- define "nexus.secretName" -}}
{{- default (printf "%s-secrets" (include "nexus.fullname" .)) .Values.secrets.existingSecret -}}
{{- end -}}

{{- define "nexus.databaseUrl" -}}
{{- if .Values.dev.postgres.enabled -}}
{{- /* Fully qualified: KEDA's operator resolves this from its own namespace. */ -}}
{{- printf "postgresql+asyncpg://nexus:%s@%s-postgres.%s.svc.cluster.local:5432/nexus" .Values.dev.postgres.password (include "nexus.fullname" .) .Release.Namespace -}}
{{- else -}}
{{- required "database.url is required (or enable dev.postgres)" .Values.database.url -}}
{{- end -}}
{{- end -}}

{{- define "nexus.redisUrl" -}}
{{- if .Values.dev.redis.enabled -}}
{{- printf "redis://%s-redis:6379/0" (include "nexus.fullname" .) -}}
{{- else -}}
{{- required "redis.url is required (or enable dev.redis)" .Values.redis.url -}}
{{- end -}}
{{- end -}}

{{/* Env shared by the API, workers and the migration job. */}}
{{- define "nexus.appEnv" -}}
- name: JOB_WORKERS
  value: {{ ternary 0 .Values.api.jobWorkers .Values.worker.enabled | quote }}
{{- if and .Values.gateway.enabled .Values.gateway.useForApi }}
- name: LLM_PROVIDER
  value: gateway
- name: GATEWAY_URL
  value: {{ printf "http://%s-gateway:%v" (include "nexus.fullname" .) .Values.gateway.port | quote }}
- name: DEFAULT_LLM_MODEL
  value: {{ .Values.gateway.model | quote }}
{{- end }}
{{- end -}}

{{- define "nexus.appEnvFrom" -}}
- configMapRef:
    name: {{ include "nexus.fullname" . }}-config
- secretRef:
    name: {{ include "nexus.secretName" . }}
{{- end -}}

{{/* Blocks until the database schema reaches the Alembic head revision. */}}
{{- define "nexus.waitForSchema" -}}
- name: wait-for-schema
  image: {{ include "nexus.image" .Values.images.api }}
  imagePullPolicy: {{ .Values.global.imagePullPolicy }}
  command: ["sh", "-c", "until alembic current 2>/dev/null | grep -q '(head)'; do echo waiting for migrations; sleep 2; done"]
  envFrom:
    {{- include "nexus.appEnvFrom" . | nindent 4 }}
  securityContext:
    {{- toYaml .Values.containerSecurityContext | nindent 4 }}
  volumeMounts:
    - {name: tmp, mountPath: /tmp}
{{- end -}}
