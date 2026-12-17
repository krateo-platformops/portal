{{/* COPIED FROM helm/compositions-page/templates/_ready-failure.tpl so this chart can include portal.readyFailureDefs (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  portal.readyFailureDefs: why a composition is not Ready, in the words of its own Ready condition, for the
  Status card (audit #75). The list card already says it ("Helm install failed: values do not match the
  schema ..."); the detail page showed only that something was wrong. It is the condition's message verbatim, so the
  page never invents a cause. A Ready with no message gives "": a bare reason code is not an explanation.
  Ready True, or no Ready condition, gives "" - unless the last reconcile failed (Synced=False, reason ReconcileError, which core-provider writes for a failed
  upgrade: Ready is not written by it and keeps its last value), when it is that Synced message verbatim, so the card never says Ready alone over a failed change.
  An install that is InstallFailing already prints the chart's own last error
  (portal.installRecoveryDefs, installErrorLine), and two lines for one failure would repeat it, so that case
  gives "" too. Input: the composition. readyFailureTone: "danger" for Ready=False, "secondary" for Unknown.

  Requires portal.installRecoveryDefs before it. Defs only, one line each, no single quote.
*/}}
{{- define "portal.readyFailureDefs" -}}
def readyCondition: [ (.status.conditions // [])[]? | select(.type == "Ready") ] | first; def syncFailure: [ (.status.conditions // [])[]? | select(.type == "Synced" and .status == "False" and .reason == "ReconcileError") ] | first; def readyFailureLine: readyCondition as $c | if $c == null or ($c.status // "") == "True" then ((syncFailure // {}) | (.message // "") | tostring) elif installErrorLine != "" then "" else (($c.message // "") | tostring | ltrimstr("Composition health is unknown: ")) end; def readyFailureTone: if ((readyCondition.status // "") == "False") or ((readyCondition.status // "") != "Unknown" and syncFailure != null) then "danger" else "secondary" end;
{{- end -}}
