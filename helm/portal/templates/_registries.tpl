{{/*
  registries.* — the Marketplace registry fetcher (templates/marketplace-registries.fetcher.yaml).

  registries.enabled — "true" when the feature is on. marketplace.registries is OPTIONAL in values, so every read goes through
  `default dict`.
*/}}
{{- define "registries.enabled" -}}
{{- if (((.Values.marketplace | default dict).registries) | default dict).enabled -}}true{{- end -}}
{{- end -}}

{{/* registries.values — the marketplace.registries map, with a dict when absent. */}}
{{- define "registries.values" -}}
{{- (((.Values.marketplace | default dict).registries) | default dict) | toYaml -}}
{{- end -}}

{{/*
  registries.container — the fetcher container, shared by the CronJob and the Jobs Kyverno generates. args: dict { ctx: $, mode: "all"|"one"|"probe", name: "<jq-free literal or empty>" }
  The script is mounted from the registry-fetcher ConfigMap. The Job's own environment names what to do; nothing is read from a
  shell variable the registry's data could set.
*/}}
{{- define "registries.image" -}}
{{- (include "registries.values" .ctx | fromYaml).fetcherImage -}}
{{- end -}}

{{/* registries.env — the fetcher's settings as container env entries (block YAML). */}}
{{- define "registries.env" -}}
{{- $r := include "registries.values" . | fromYaml -}}
- {name: NAMESPACE, value: {{ .Release.Namespace | quote }}}
- {name: INDEX_CONFIGMAP, value: {{ $r.indexConfigMapName | quote }}}
- {name: BUILTIN_CONFIGMAP, value: {{ ((.Values.marketplace | default dict).configMapName | default "blueprints-catalog-index") | quote }}}
- {name: CREDENTIALS_NAMESPACE, value: {{ ($r.credentialsNamespace | default "") | quote }}}
- {name: LISTED_ANNOTATION, value: {{ $r.listedAnnotation | quote }}}
- {name: LISTED_VALUE, value: {{ $r.listedValue | quote }}}
- {name: CREDENTIALS_CONFIGMAP, value: {{ $r.credentialsListConfigMapName | quote }}}
{{- end -}}

{{/* registries.envCel — the same entries as CEL map literals, for the Kyverno policy. */}}
{{- define "registries.envCel" -}}
{{- $r := include "registries.values" . | fromYaml -}}
{"name": dyn("NAMESPACE"), "value": dyn({{ .Release.Namespace | quote }})},
{"name": dyn("INDEX_CONFIGMAP"), "value": dyn({{ $r.indexConfigMapName | quote }})},
{"name": dyn("BUILTIN_CONFIGMAP"), "value": dyn({{ ((.Values.marketplace | default dict).configMapName | default "blueprints-catalog-index") | quote }})},
{"name": dyn("CREDENTIALS_NAMESPACE"), "value": dyn({{ ($r.credentialsNamespace | default "") | quote }})},
{"name": dyn("LISTED_ANNOTATION"), "value": dyn({{ $r.listedAnnotation | quote }})},
{"name": dyn("LISTED_VALUE"), "value": dyn({{ $r.listedValue | quote }})},
{"name": dyn("CREDENTIALS_CONFIGMAP"), "value": dyn({{ $r.credentialsListConfigMapName | quote }})}
{{- end -}}

{{/* registries.credentialsNamespace — the namespace of the registry credentials; the render STOPS if it is empty or is the release namespace, or the cluster is older than Kubernetes 1.30. */}}
{{/* The fetcher's Role may read every Secret in that namespace, so it must be a namespace of its own that holds registry credentials and nothing else; and the two refusals */}}
{{/* (who may use the fetcher's service account, created-by) are the API server's own ValidatingAdmissionPolicy, which needs 1.30+ (one rule, no second enforcer). */}}
{{- define "registries.credentialsNamespace" -}}
{{- $r := include "registries.values" . | fromYaml -}}
{{- if semverCompare "<1.30.0-0" .Capabilities.KubeVersion.Version -}}
{{- fail (printf "marketplace.registries needs Kubernetes 1.30 or later (ValidatingAdmissionPolicy and its authorizer), this cluster is %s. Turn marketplace.registries.enabled off or upgrade the cluster." .Capabilities.KubeVersion.Version) -}}
{{- end -}}
{{- $c := $r.credentialsNamespace | default "" -}}
{{- if eq $c "" -}}
{{- fail "marketplace.registries.credentialsNamespace is empty: set it to a namespace of its own that holds registry credentials and nothing else (the fetcher may read every Secret in it)." -}}
{{- end -}}
{{- if eq $c .Release.Namespace -}}
{{- fail (printf "marketplace.registries.credentialsNamespace is the release namespace (%s): use a namespace of its own that holds registry credentials and nothing else, because the fetcher may read every Secret in it. The identity that deploys this chart needs the right to list Secrets in that namespace (it decides who may change the fetcher's CronJob): grant it there, for example with a Role holding get and list on secrets." .Release.Namespace) -}}
{{- end -}}
{{- $c -}}
{{- end -}}

{{/* registries.podSpec — the pod spec (incl. service account) of a Job, CronJob or Pod, as a CEL expression over `object` or `oldObject` (the argument). */}}
{{- define "registries.podSpec" -}}
({{ . }}.kind == "Pod" ? {{ . }}.spec : ({{ . }}.kind == "Job" ? {{ . }}.spec.template.spec : {{ . }}.spec.jobTemplate.spec.template.spec))
{{- end -}}
