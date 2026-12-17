{{/*
  dashboard.announcementsOn: "true" when this install names the RESTAction that serves announcements (values `announcements.apiRef`, no default),
  else "". Every announcements widget and every place that adds it to a page is inside this test, so an install that sets nothing gets today's page.
*/}}
{{- define "dashboard.announcementsOn" -}}
{{- if and .Values.announcements .Values.announcements.apiRef .Values.announcements.apiRef.name .Values.announcements.apiRef.namespace }}true{{ end -}}
{{- end -}}
