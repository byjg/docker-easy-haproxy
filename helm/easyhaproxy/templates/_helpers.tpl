{{/*
Expand the name of the chart.
*/}}
{{- define "easyhaproxy.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
We truncate at 63 chars because some Kubernetes name fields are limited to this (by the DNS naming spec).
If release name contains chart name it will be used as a full name.
*/}}
{{- define "easyhaproxy.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Create chart name and version as used by the chart label.
*/}}
{{- define "easyhaproxy.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "easyhaproxy.labels" -}}
helm.sh/chart: {{ include "easyhaproxy.chart" . }}
{{ include "easyhaproxy.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels
*/}}
{{- define "easyhaproxy.selectorLabels" -}}
app.kubernetes.io/name: {{ include "easyhaproxy.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Create the name of the service account to use
*/}}
{{- define "easyhaproxy.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "easyhaproxy.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}

{{/*
"true" when the stats page and dashboard are served. Missing from older values means enabled.
*/}}
{{- define "easyhaproxy.statsEnabled" -}}
{{- if dig "enabled" true .Values.easyhaproxy.stats }}true{{ end }}
{{- end }}

{{/*
The variables the chart sets itself, as a YAML list. extraEnv overrides them by name.
*/}}
{{- define "easyhaproxy.env" -}}
- name: EASYHAPROXY_DISCOVER
  value: kubernetes
- name: HAPROXY_STATS_ENABLE
  value: {{ include "easyhaproxy.statsEnabled" . | default "false" | quote }}
- name: HAPROXY_USERNAME
  value: {{ .Values.easyhaproxy.stats.username | quote }}
- name: HAPROXY_PASSWORD
  value: {{ .Values.easyhaproxy.stats.password | quote }}
{{- if .Values.easyhaproxy.stats.corsOrigin }}
- name: HAPROXY_STATS_CORS_ORIGIN
  value: {{ .Values.easyhaproxy.stats.corsOrigin | quote }}
{{- end }}
- name: EASYHAPROXY_REFRESH_CONF
  value: {{ .Values.easyhaproxy.refresh | quote }}
- name: HAPROXY_CUSTOMERRORS
  value: {{ .Values.easyhaproxy.customErrors | quote }}
- name: EASYHAPROXY_SSL_MODE
  value: {{ .Values.easyhaproxy.sslMode | quote }}
- name: EASYHAPROXY_LOG_LEVEL
  value: {{ .Values.easyhaproxy.logLevel.easyhaproxy | quote }}
- name: HAPROXY_LOG_LEVEL
  value: {{ .Values.easyhaproxy.logLevel.haproxy | quote }}
- name: CERTBOT_LOG_LEVEL
  value: {{ .Values.easyhaproxy.logLevel.certbot | quote }}
{{- if .Values.easyhaproxy.certbot.email }}
- name: EASYHAPROXY_CERTBOT_EMAIL
  value: {{ .Values.easyhaproxy.certbot.email | quote }}
{{- end }}
- name: POD_NAMESPACE
  valueFrom:
    fieldRef:
      fieldPath: metadata.namespace
- name: EASYHAPROXY_UPDATE_INGRESS_STATUS
  value: {{ .Values.ingressStatus.enabled | quote }}
- name: EASYHAPROXY_DEPLOYMENT_MODE
  value: {{ .Values.ingressStatus.deploymentMode | quote }}
{{- if .Values.ingressStatus.externalHostname }}
- name: EASYHAPROXY_EXTERNAL_HOSTNAME
  value: {{ .Values.ingressStatus.externalHostname | quote }}
{{- end }}
- name: EASYHAPROXY_STATUS_UPDATE_INTERVAL
  value: {{ .Values.ingressStatus.updateInterval | quote }}
{{- if .Values.service.create }}
- name: EASYHAPROXY_SERVICE_NAME
  value: {{ include "easyhaproxy.fullname" . | quote }}
{{- end }}
{{- end }}
