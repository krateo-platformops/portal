{{/* COPIED FROM helm/portal/templates/_access-answer.tpl so this chart can include portal.accessAnswerDefs (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  portal.accessAnswerDefs: how a filter READS what an `access` stage (snowplow #1730, 1.12.92) answered. The stage's result is ALWAYS a list, one
  `{verb, group, resource, namespace, name, allowed}` per iterator element, in iterator order; a stage that FAILED leaves an errorKey entry and no
  result; an empty iterator leaves `[]`. Nothing here ever turns "no answer" into "denied": the caller decides what a missing answer means
  (the controls built on it stay enabled and the apiserver decides, or fail closed, as the page chose).

    accessAnswers($v)  the answer entries of one stage, as a list of objects (null, one object or a list all read the same);
    accessVerdict($v)  null when there is no entry (the stage failed, or its iterator was empty), else whether the FIRST entry says allowed.
    readVerdict($v)    over a stage with one entry per kind or place: "allowed" when EVERY entry says allowed, "refused" when every entry says not allowed, else "unknown" (no entry, a mix, a failed stage).

  The attribute a stage asks (verb, group, resource, namespace, name) is its own: the stages differ too much to share one, so each declares its `access` block.
  `name` is honoured by snowplow only for get, update, patch and delete; for list, watch, create and the rest it is dropped.
  It answers from RBAC only: it can say no where the cluster would say yes (an authorizer other than RBAC, a rule that names a subresource), never the other way.
*/}}
{{- define "portal.accessAnswerDefs" -}}
def accessAnswers($v): [ ($v // empty) | [ . ] | flatten | .[] | objects ];
def accessVerdict($v): (accessAnswers($v) | .[0] // null) | if . == null then null else (.allowed == true) end;
def readVerdict($v): accessAnswers($v) as $a | if ($a | length) == 0 then "unknown" elif ($a | all(.allowed == true)) then "allowed" elif ($a | all(.allowed == false)) then "refused" else "unknown" end;
{{- end -}}
