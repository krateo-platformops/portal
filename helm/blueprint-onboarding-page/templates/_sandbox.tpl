{{/*
  THE SANDBOX REQUEST'S REFUSAL, as the action's error. blueprint-sandbox's request policy (krateo-sandbox-request) refuses a create with exactly one message, each starting
  `blueprint-sandbox:` (docs/blueprint-sandbox.md, "The request: refusals"):
    blueprint-sandbox: only rollout approvers can start a sandbox test.
    blueprint-sandbox: a test request carries the data key blueprint and nothing else.
    blueprint-sandbox: <blueprint>: no blueprint record exists; register the blueprint first.
    blueprint-sandbox: <blueprint>: the record's current version is not validated; validate it before testing.
    blueprint-sandbox: too many sandbox tests are running (<maxRuns>); try again when one has finished.
    (and three more that the page cannot trigger)
  The apiserver wraps it with the policy's name (`Policy krateo-sandbox-request failed:`): HTTP 400, a message and nothing else, so the text is shown from the prefix on, the prefix
  dropped, and never as "400 Bad Request". The match needs a character that cannot be part of a name before it. A request that already exists (409, reason AlreadyExists: the request is
  named run-<blueprint>, so one object of that name means a run is already requested) says what the button's own reason says. Any other failure is shown as it came. The input is the
  action's jq input: the response is `.response`. No single quote, so it can sit in a single-quoted YAML string.
*/}}
{{- define "blueprint.sandboxRefusal" -}}
(.response.message // "") as $m | if (.response.reason // "") == "AlreadyExists" then "A run is already requested for this blueprint." else (([ $m | match("(^|[^-A-Za-z0-9_])blueprint-sandbox:\\s*"; "g") ] | first) as $at | if $at == null then $m else $m[($at.offset + $at.length):] end) end
{{- end -}}
