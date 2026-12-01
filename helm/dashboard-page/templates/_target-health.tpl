{{/* COPIED FROM helm/portal/templates/_target-health.tpl so this chart can include the portal define it carries (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  portal.targetHealthDefs — what a KubernetesTarget's status says about it, read ONE way by every
  page that shows or offers a cluster: the clusters root (restaction.clusters-list) and the two
  pickers a person deploys with (restaction.fleet-rollout-formdef, restaction.blueprint-install-formdef).
  A define lives in the chart that declares it, so this file is copied into each of those page
  charts under a COPIED FROM header; scripts/test-copied-helpers.py keeps the copies byte-identical.

  Kubernetes 1.36 is the floor for a remote target (GA MutatingAdmissionPolicy, core-provider
  docs/how-to/remote-target-credentials.md).

  WHY a target is not usable comes from its Ready condition. core-provider 2.13.155 writes a
  structured Ready.reason (CredentialsUnreadable, AuthFailed, Unreachable, VersionTooOld; Available
  when healthy), and the defs key on it when it is there. A core-provider that writes none falls back
  to the TWO message prefixes it writes (`cannot build target clients`, `target discovery failed`)
  and then to the message as it is, and reads "below the floor" from status.version. TEMPORARY: delete
  the fallback once the reasons are the floor.

  A picker offers a target only when it is Healthy, Ready is not False and it is not below the floor:
  Down, never probed, below 1.36 and any other not-ready target is LEFT OUT and named, with the reason,
  by targetNotices. A target is offered only from the namespace the CompositionDefinition will live in,
  the only place core-provider resolves a targetRef.

  Defs only (and `#` comment lines): it opens a jq program in a filter block, never a single-quoted string.
  Inputs, by def: belowFloor takes a version string; reasonLabel a Ready reason (string); targetRow a
  KubernetesTarget as the apiserver serves it; targetChoices a list of targetRow outputs.
*/}}
{{- define "portal.targetHealthDefs" -}}
def hubLabel: "This platform (hub)";
def belowFloor: ([ ((if type == "string" then . else "" end) | capture("^v?(?<maj>[0-9]+)\\.(?<min>[0-9]+)")) ] | first) as $m | if $m == null then false else (($m.maj | tonumber) as $a | ($m.min | tonumber) as $b | ($a < 1 or ($a == 1 and $b < 36))) end;
def reasonLabel: ({ "CredentialsUnreadable": "Credentials unreadable", "AuthFailed": "Credential rejected", "Unreachable": "Unreachable", "VersionTooOld": "Below 1.36" }[.] // null);
def whyLabel($msg): if ($msg | startswith("cannot build target clients")) then "Credentials unreadable" elif ($msg | startswith("target discovery failed")) then "Discovery failed" else $msg end;
def targetRow: ([ .status.conditions[]? | select(.type == "Ready") ] | first // {}) as $ready | { name: .metadata.name, namespace: (.metadata.namespace // ""), conn: (.status.connectionStatus // ""), version: (.status.version // ""), msg: ($ready.message // ""), ready: ($ready.status // ""), reason: ($ready.reason // "") };
def targetClass: (.version | belowFloor) as $old | if .conn == "Down" then "down" elif (.reason == "VersionTooOld" or $old) then "below" elif (.conn == "Healthy" and .ready != "False") then "ok" elif .conn == "Healthy" then "notready" else "unknown" end;
def targetLabel: (.reason | reasonLabel) as $r | if $r != null then $r elif .msg != "" then (whyLabel(.msg) | .[0:140]) else "" end;
def targetWhy: targetLabel as $l | if .class == "down" then (.name + " is Down" + (if $l != "" then ": " + $l else "" end)) elif .class == "below" then (if .version != "" then (.name + " runs " + .version + ", below the 1.36 floor") else (.name + " is below the 1.36 floor") end) elif .class == "notready" then (.name + " is not ready" + (if $l != "" then ": " + $l else "" end)) elif $l != "" then (.name + " is not ready: " + $l) else (.name + " has not been probed yet") end;
def targetChoices($targets; $ns): [ ($targets // [])[] | select(.namespace == $ns) | . + { class: targetClass } ] as $mine | { allowed: ([ $mine[] | select(.class == "ok") | .name ] | unique), excluded: ([ $mine[] | select(.class != "ok") | { name, class, text: targetWhy } ] | sort_by(.name)) };
# THE PRIVATE-CHART RULE (core-provider#759). A remote cluster pulls the chart itself and needs the chart credential Secret on
# it, which core-provider does not copy yet, so a blueprint whose chart has spec.chart.credentials cannot install remotely. TEMPORARY:
# remove once the core-provider release with the #759 fix is pinned, by making the body of privateChartRule just `.`; the notice
# in targetNotices then never fires and nothing else changes; likewise make privateChartInstallNotice return [] (the Marketplace
# install form cannot know the chart is private, so it says it instead). Input: targetChoices output; $spec: the origin CD spec.
def privateChartRule($spec): if ((($spec.chart // {}).credentials // {}) | length) > 0 then (.allowed = [] | .privateChart = true) else . end;
def privateChartInstallNotice($c): if (($c.allowed // []) | length) > 0 then [ { title: "Private charts stay on this platform", description: ["If this chart needs credentials (a private chart), choose This platform (hub): remote clusters can't pull private charts yet (core-provider#759)."] } ] else [] end;
def targetNotices($c; $failed): (if $c.privateChart == true then [ { type: "warning", title: "This blueprint's chart is private", description: ["This blueprint's chart is private. Remote clusters can't pull private charts until core-provider copies the chart credential to them (core-provider#759)."] } ] else [] end) + (if $failed then [ { type: "warning", title: "The clusters could not be read", description: ["No cluster could be offered. Try again, or ask a platform admin whether you may list clusters."] } ] else [] end) + (($c.excluded | length) as $n | if $n == 0 then [] else [ { type: "warning", title: (if $n == 1 then "1 cluster is left out" else (($n | tostring) + " clusters are left out") end), description: ([ $c.excluded[0:8][] | .text + "." ] + (if $n > 8 then [ "and " + (($n - 8) | tostring) + " more." ] else [] end)) } ] end);
{{- end -}}
