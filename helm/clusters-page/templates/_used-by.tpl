{{/*
  portal.usedByDefs — what a KubernetesTarget's status.usedBy says about the definitions on it (core-provider
  2.13.155): { definitionCount, definitions: [{name}] (sorted, at most 100), truncated, observedAt }. It counts
  DEFINITIONS only (a CompositionDefinition whose spec.deploy.targetRef names the target, in the target's own
  namespace), never the compositions that run from them.

  It is read where the portal counts definitions per target, the Clusters root (restaction.clusters-list) and
  the cluster detail (restaction.cluster-detail: the Blueprints count and Retire's impact): when status.usedBy
  is there it is the count, and when it is not (a core-provider before 2.13.155) the portal's own scan of the
  CompositionDefinitions the caller may list is, as it always was. NEVER BOTH: usedByOf returns null when the
  field is absent, and the caller takes one or the other for one figure. The difference is real: usedBy counts
  every definition, the scan only the ones the caller may list.

  usedByOf takes a status.usedBy object (or null) and gives { count, names, truncated } or null. usedByNames
  gives the first eight names and, when there are more definitions than names shown (a truncated list, or a
  long one), " and N more".

  Defs only (no `#` comment lines: this is included into folded blocks): it opens a jq program in a filter
  block, never a single-quoted string.
*/}}
{{- define "portal.usedByDefs" -}}
def usedByOf: if type == "object" and ((.definitionCount // null) | type) == "number" then { count: .definitionCount, names: ([ (.definitions // [])[]? | (if type == "object" then (.name // "") elif type == "string" then . else "" end) | select(. != "") ]), truncated: (.truncated == true) } else null end;
def usedByNames($u): ($u.names[0:8]) as $shown | ($shown | join(", ")) + (if $u.count > ($shown | length) then (if ($shown | length) == 0 then "" else " and " end) + (($u.count - ($shown | length)) | tostring) + " more" else "" end);
{{- end -}}
