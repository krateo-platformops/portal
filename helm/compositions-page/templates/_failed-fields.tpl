{{/*
  portal.failedFieldsDefs: the status fields a composition's last projection could not compute
  (status.failedFields, core-provider >= 2.13.174): the statusDataTemplate forPaths whose expression errored,
  as declared (e.g. access.url), sorted and de-duplicated. [] means the projection ran and nothing failed;
  ABSENT means none ran, or the CRD is not regenerated yet. Both give [] here, so the Status card draws
  nothing, never a "fine" signal. Non-string and empty elements are dropped. It is not
  status.unrefreshedFields (the fields an old value remains in): a path can be in both, and each says its own thing.
  Input: the composition. Defs only, one line each, no single quote.
*/}}
{{- define "portal.failedFieldsDefs" -}}
def failedFields: ((.status.failedFields // []) | if type == "array" then [ .[] | select(type == "string" and . != "") ] | unique else [] end);
{{- end -}}
