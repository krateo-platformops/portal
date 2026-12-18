{{/* The create wizard's parent route: where Cancel goes when ?from names no in-app page. One */}}
{{/* source for the formdef RESTAction's cancelTo and the form's static fallback. */}}
{{- define "blueprints-page.createParent" -}}
{{- .Values.createCancelTo | default "/compositions" -}}
{{- end -}}
