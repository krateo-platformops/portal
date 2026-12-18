{{/*
  portal.readCauseKeyDefs — the catalog key of a failed read's class, built on readCauseKind
  (portal.readFailureDefs, which must be included first):

    readCauseKey   "app.shared.read-cause.denied" | ".timeout" | ".unreachable" | ".notfound" | ".other", one per value of
                   readCauseKind. A COMPLETE phrase, to show on its own (a Details line, a label), never inside another
                   translated sentence. Emit it beside readCause, which stays the English fallback.

  It is its own define, not part of readFailureDefs, so a chart that does not show the phrase does not carry the keys (the
  chart-keys lint pins every key a filter can emit). A page that wants it copies this file under a COPIED FROM header and
  includes it after readFailureDefs: scripts/test-copied-helpers.py keeps the copy identical.
*/}}
{{- define "portal.readCauseKeyDefs" -}}
def readCauseKey: readCauseKind | if . == "denied" then "app.shared.read-cause.denied" elif . == "timeout" then "app.shared.read-cause.timeout" elif . == "unreachable" then "app.shared.read-cause.unreachable" elif . == "notfound" then "app.shared.read-cause.notfound" else "app.shared.read-cause.other" end;
{{- end }}
