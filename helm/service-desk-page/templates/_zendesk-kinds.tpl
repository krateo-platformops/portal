{{/*
  servicedesk.zendeskThreadAPIVersion: where the zendesk-kog 0.5.0 thread kinds are served, all three at v1alpha1 (their OAS assets say
  info.version v1alpha1; ZendeskRequest itself is v2, see _zendesk.tpl):
    ZendeskRequestConversation  zendeskrequestconversations  the public comments of a request (read-only, status.comments)
    ZendeskRequestHistory       zendeskrequesthistories      its status and times, including when it was solved (read-only)
    ZendeskRequestReply         zendeskrequestreplies        one public comment written to the request (fire-once, create-only)
  Their own file, not _zendesk.tpl: that one is copied byte for byte into incidents-page, which has no use for them.
  All three are OFF by default in the zendesk-kog chart (restDefinitions.conversation / history / reply .enabled) and need a Configuration of
  their own per organisation (zendesk-organisations: organisations[].conversation / history / reply: true). Where one is off, the apiserver
  answers 404 "could not find the requested resource" and the page says replies are not available on this installation.
  Linked to a request NOT by name or label but by spec.request_id (an integer), equal to ZendeskRequest status.id.
*/}}
{{- define "servicedesk.zendeskThreadAPIVersion" -}}{{ include "servicedesk.zendeskGroup" . }}/v1alpha1{{- end -}}
