{{/* COPIED FROM helm/portal/templates/_read-failure.tpl so blueprint-onboarding-page can include portal.readFailureDefs (a define lives in the chart that declares it). Keep it byte-identical below this header: scripts/test-copied-helpers.py. */}}
{{/*
  portal.readFailureDefs — what to SAY when a read failed: a fixed sentence fragment per failure
  class, never the backend's own words.

  A step that runs under continueOnError + errorKey leaves its failure under the key: snowplow
  stores a list of what each failing call returned, a Status-shaped object ({code, reason, message})
  or a transport error's string. A transport error embeds the whole request (`Get "http://
  clickhouse:8123/?query=SELECT ..."`) and a Status the apiserver's sentence; printing either puts a
  query URL, an internal endpoint name or SQL into the page (portal audit #29, #50). The page names
  the cause by CLASS, chosen from the error's code, its reason or, for a bare transport string, its
  shape; the text itself is only ever used to pick the class and is never returned.

  Input of every def: the errorKey value as it is: null, a string, an object, a list of them, or a
  list of several errorKeys' values (`[ .a, .b ]`). Nothing to read is the "an unexpected error" class.

    readCauseKind  "denied" | "timeout" | "unreachable" | "notfound" | "failed", the worst class
                   present (denied, then timeout, unreachable, notfound);
    readCause      the fragment for a sentence: "access was denied", "the read timed out",
                   "the source could not be reached", "it was not found", "an unexpected error".
                   Use it where the raw text used to sit:
                   "The agents could not be read (" + (.agentsError | readCause) + ")."
    readCauseSlug  the class a TRANSLATED sentence names, one of "denied" | "unreachable" | "unexpected":
                   a timeout is "unreachable" (it did not answer), a not-found is "failed". A page
                   emits it beside its text; the widget maps it to a catalog key written out as
                   literals (lint-chart-keys), so each key is reviewed.
    readCauseCode  the HTTP status of the failure (the highest when several calls failed), 0 when it carried
                   none (a transport error). A number, never text: with the name of what was read it
                   is what an administrator needs, and a page may print it.
    errCause       readCause, or "" when there is nothing to report (null, [], "": the read
                   succeeded). The drop-in for a `def errText` that returned the raw message and was
                   tested `!= ""` to mean "this step failed".
    notServed($e)  true when EVERY entry of the errorKey is a 404: positive evidence that the KIND is
                   not served on this platform (no CRD), which is a fact about the platform and not a
                   fault. The apiserver answers 404 to a list of a resource type it does not serve ("404
                   page not found" for an unknown group, "the server could not find the requested
                   resource" for an unknown kind in a served one) and snowplow keeps that code on the
                   entry (Status.code); a list of a served type never answers 404. Anything else (a 403,
                   a 5xx, a bare string, a mix with one non-404) is a read that failed. Use it on a LIST:
                   a GET by name answers 404 for a missing object too. No extra call, and no CRD read
                   (a tenant cannot read CustomResourceDefinitions).

  The raw text may still ride a `readError` field for the prompt a button carries to Agentiko, never
  a field a widget prints (a widget says `readCause`). test-no-raw-error-text.py fails a RESTAction
  whose output, or a widget that reads `readError`, prints it. Each def is free of single quotes,
  so it can sit in a single-quoted `${ ... }` expression, but is not one line: include it with
  `{{- include "portal.readFailureDefs" . | nindent N }}`.
*/}}
{{- define "portal.readFailureDefs" -}}
def readCauseKind: [ [.] | flatten[] | select(. != null and . != "" and . != []) | if type == "object" then { c: (((.code // 0) | tonumber?) // 0), r: ((.reason // "") | tostring), m: ((.message // .error // "") | tostring) } else { c: 0, r: "", m: tostring } end ] as $e | if any($e[]; .c == 401 or .c == 403 or .r == "Forbidden" or .r == "Unauthorized" or (.m | test("forbidden|unauthorized|not allowed|permission denied"; "i"))) then "denied" elif any($e[]; .c == 408 or .c == 504 or .r == "Timeout" or .r == "GatewayTimeout" or (.m | test("timeout|timed out|deadline exceeded"; "i"))) then "timeout" elif any($e[]; .c == 502 or .c == 503 or .r == "ServiceUnavailable" or (.m | test("connection refused|no such host|dial tcp|connection reset|unreachable|EOF|unavailable"; "i"))) then "unreachable" elif any($e[]; .c == 404 or .r == "NotFound" or (.m | test("not found|\\b404\\b|could not find the requested resource|no matches for"; "i"))) then "notfound" else "failed" end;
def readCause: readCauseKind | if . == "denied" then "access was denied" elif . == "timeout" then "the read timed out" elif . == "unreachable" then "the source could not be reached" elif . == "notfound" then "it was not found" else "an unexpected error" end;
def readCauseSlug: readCauseKind | if . == "denied" then "denied" elif . == "timeout" or . == "unreachable" then "unreachable" else "unexpected" end;
def readCauseCode: [ [.] | flatten[] | objects | ((.code // 0) | tonumber?) // 0 | select(. >= 400 and . < 600) ] | max // 0;
def errCause: if ([ [.] | flatten[] | select(. != null and . != "" and . != []) ] | length) == 0 then "" else readCause end;
def notServed($e): if $e == null then false else ( [ ($e | if type == "array" then .[] else . end) ] ) as $l | (($l | length) > 0) and all($l[]; type == "object" and .code == 404) end;
{{- end }}
