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

{{/* registries.nativeGuards — "true" (non-empty) when the two refusals (who may use the fetcher's service account; created-by cannot change) are enforced by the API server's own */}}
{{/* ValidatingAdmissionPolicy (Kubernetes 1.30+), so they hold even while Kyverno is stopped. marketplace.registries.nativeGuards: auto (the cluster says), on, off. */}}
{{- define "registries.nativeGuards" -}}
{{- $r := include "registries.values" . | fromYaml -}}
{{- $m := $r.nativeGuards | default "auto" -}}
{{- if or (eq $m "on") (and (eq $m "auto") (.Capabilities.APIVersions.Has "admissionregistration.k8s.io/v1/ValidatingAdmissionPolicy")) -}}true{{- end -}}
{{- end -}}

{{/* registries.podSpec — the pod spec (incl. service account) of a Job, CronJob or Pod, as a CEL expression over `object` or `oldObject` (the argument). */}}
{{- define "registries.podSpec" -}}
({{ . }}.kind == "Pod" ? {{ . }}.spec : ({{ . }}.kind == "Job" ? {{ . }}.spec.template.spec : {{ . }}.spec.jobTemplate.spec.template.spec))
{{- end -}}
