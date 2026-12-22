{{/* Which way people are added on Settings > Users: the one chart value, never a name in a template. */}}
{{/* settings.identityProvider renders "true" (and nothing otherwise) when users.accounts is identityProvider. */}}
{{- define "settings.identityProvider" -}}
{{- if eq ((.Values.users).accounts | default "local") "identityProvider" -}}true{{- end -}}
{{- end -}}
