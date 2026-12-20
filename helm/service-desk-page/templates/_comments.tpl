{{/*
  servicedesk.zendeskCommentsAPIVersion: where ZendeskRequestComments is served (zendesk-kog, krateo-blueprints/zendesk-provider-kog#21).
  Its own file, not _zendesk.tpl: that one is copied byte for byte into incidents-page, which has no use for comments.
  The kind exists only where zendesk-kog runs with restDefinitions.comments.enabled and the organisation has commentsConfiguration: true.
*/}}
{{- define "servicedesk.zendeskCommentsAPIVersion" -}}{{ include "servicedesk.zendeskGroup" . }}/v1{{- end -}}
