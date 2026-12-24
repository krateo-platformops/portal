{{/* COPIED FROM helm/portal/templates/_tenancy-label.tpl so blueprint-onboarding-page can include tenancy.label, tenancy.labelSelect, tenancy.labelSelector and tenancy.labelText (a define lives in the chart that declares it). Keep it byte-identical below this header: scripts/test-copied-helpers.py. */}}
{{/*
  tenancy.label: the label that marks a Namespace as a tenant's, as JSON {key, value}. Call it with (dict "ctx" . "default" "<what unset means here>").

  `tenancy.label` (chart value) is `key` (a Namespace carrying the label with any non-empty value is a tenant's) or `key=value` (only a Namespace
  whose label equals the value is). Unset, every place reads `krateo.io/tenant=true` (a Namespace whose label is exactly "true"; scripts/test-tenancy-label.py checks that every call passes that one default). An installation sets the label explicitly, the same in every chart. A customer's own portal sets what its namespaces already carry, e.g. `app.kubernetes.io/name=team-environment`, and every
  place that recognises a tenant then agrees. The text goes into a jq string and a URL query, so it is held to what a Kubernetes label key and
  value may hold; anything else fails the render, never a quietly empty list.
  This file is the source; blueprint-onboarding-page, dashboard-page, incidents-page, alerts-page, observability-page and blueprints-page carry a COPIED FROM copy (scripts/test-copied-helpers.py).
*/}}
{{- define "tenancy.label" -}}
{{- $raw := default .default ((.ctx.Values.tenancy | default dict).label) | toString | trim -}}
{{- if not (regexMatch "^([A-Za-z0-9]([-A-Za-z0-9_.]*[A-Za-z0-9])?/)?[A-Za-z0-9]([-A-Za-z0-9_.]*[A-Za-z0-9])?(=([A-Za-z0-9]([-A-Za-z0-9_.]*[A-Za-z0-9])?)?)?$" $raw) -}}
{{- fail (printf "tenancy.label %q is not a label key or key=value" $raw) -}}
{{- end -}}
{{- $parts := splitList "=" $raw -}}
{{- $value := "" -}}
{{- if gt (len $parts) 1 -}}{{- $value = index $parts 1 -}}{{- end -}}
{{- dict "key" (first $parts) "value" $value | toJson -}}
{{- end -}}

{{/* tenancy.labelSelect: the jq test "this Namespace is a tenant's", over `.metadata.labels`. Same call as tenancy.label. */}}
{{- define "tenancy.labelSelect" -}}
{{- $l := include "tenancy.label" . | fromJson -}}
{{- if $l.value -}}
((.metadata.labels // {})[{{ $l.key | toJson }}] // "") == {{ $l.value | toJson }}
{{- else -}}
((.metadata.labels // {})[{{ $l.key | toJson }}] // "") != ""
{{- end -}}
{{- end -}}

{{/* tenancy.labelSelector: the same test as the labelSelector of a LIST (URL-encoded): `key` (exists) or `key=value`. */}}
{{- define "tenancy.labelSelector" -}}
{{- $l := include "tenancy.label" . | fromJson -}}
{{- if $l.value -}}{{ printf "%s=%s" $l.key $l.value | urlquery }}{{- else -}}{{ $l.key | urlquery }}{{- end -}}
{{- end -}}

{{/* tenancy.labelText: the label as an operator wrote it, for a sentence ("No Namespace is labelled ..."). Same call as tenancy.label. */}}
{{- define "tenancy.labelText" -}}
{{- $l := include "tenancy.label" . | fromJson -}}
{{- if $l.value }}{{ $l.key }}={{ $l.value }}{{ else }}{{ $l.key }}{{ end -}}
{{- end -}}
