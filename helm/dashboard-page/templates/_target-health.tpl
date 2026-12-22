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
  structured Ready.reason (CredentialsUnreadable, CredentialsNotExplicit, AuthFailed, Unreachable, VersionTooOld, TargetIsHub; Available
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
{{/* The Kubernetes floor for a remote target, "major.minor", stated ONCE. The jq targetFloor below and every chart text that takes {floor} read it. */}}
{{- define "portal.targetFloorLabel" -}}1.36{{- end -}}

{{- define "portal.targetHealthDefs" -}}
def hubLabel: "This platform (hub)";
# The Kubernetes floor for a remote target, stated ONCE: belowFloor compares against it, every English text and every {floor} catalog param reads its label.
def targetFloor: ({{ include "portal.targetFloorLabel" . | quote }} | split(".") | map(tonumber)) as $f | { major: $f[0], minor: $f[1], label: {{ include "portal.targetFloorLabel" . | quote }} };
def belowFloor: ([ ((if type == "string" then . else "" end) | capture("^v?(?<maj>[0-9]+)\\.(?<min>[0-9]+)")) ] | first) as $m | if $m == null then false else (($m.maj | tonumber) as $a | ($m.min | tonumber) as $b | ($a < targetFloor.major or ($a == targetFloor.major and $b < targetFloor.minor))) end;
def reasonLabel: ({ "CredentialsUnreadable": "Credentials unreadable", "CredentialsNotExplicit": "Credential not in the Secret", "AuthFailed": "Credential rejected", "Unreachable": "Unreachable", "VersionTooOld": ("Below " + targetFloor.label), "TargetIsHub": "This is the platform's own cluster: deploy here with a local blueprint" }[.] // null);
def whyLabel($msg): if ($msg | startswith("cannot build target clients")) then "Credentials unreadable" elif ($msg | startswith("target discovery failed")) then "Discovery failed" else $msg end;
def targetRow: ([ .status.conditions[]? | select(.type == "Ready") ] | first // {}) as $ready | { name: .metadata.name, namespace: (.metadata.namespace // ""), conn: (.status.connectionStatus // ""), version: (.status.version // ""), msg: ($ready.message // ""), ready: ($ready.status // ""), reason: ($ready.reason // "") };
def targetClass: (.version | belowFloor) as $old | if .conn == "Down" then "down" elif (.reason == "VersionTooOld" or $old) then "below" elif (.conn == "Healthy" and .ready != "False") then "ok" elif .conn == "Healthy" then "notready" else "unknown" end;
def targetLabel: (.reason | reasonLabel) as $r | if $r != null then $r elif .msg != "" then (whyLabel(.msg) | .[0:140]) else "" end;
def targetWhy: targetLabel as $l | if .reason == "TargetIsHub" and .class != "down" then (.name + " is the platform's own cluster: deploy here with a local blueprint") elif .class == "down" then (.name + " is Down" + (if $l != "" then ": " + $l else "" end)) elif .class == "below" then (if .version != "" then (.name + " runs " + .version + ", below the " + targetFloor.label + " floor") else (.name + " is below the " + targetFloor.label + " floor") end) elif .class == "notready" then (.name + " is not ready" + (if $l != "" then ": " + $l else "" end)) elif $l != "" then (.name + " is not ready: " + $l) else (.name + " has not been probed yet") end;
def targetWhyKeyed: targetLabel as $l | (.reason // "") as $rc | { name: .name, hasReason: (if $l != "" then "yes" else "no" end), reasonCode: (if ((["Unreachable", "CredentialsUnreadable", "CredentialsNotExplicit", "AuthFailed", "VersionTooOld", "TargetIsHub"] | index($rc)) != null) then $rc else "other" end), reasonText: $l, floor: targetFloor.label } as $p | if .reason == "TargetIsHub" and .class != "down" then { key: "app.shared.target-health.why-hub", params: { name: .name } } elif .class == "down" then { key: "app.shared.target-health.why-down", params: $p } elif .class == "below" then (if .version != "" then { key: "app.shared.target-health.why-below-version", params: { name: .name, version: .version, floor: targetFloor.label } } else { key: "app.shared.target-health.why-below", params: { name: .name, floor: targetFloor.label } } end) elif .class == "notready" then { key: "app.shared.target-health.why-notready", params: $p } elif $l != "" then { key: "app.shared.target-health.why-notready-reason", params: $p } else { key: "app.shared.target-health.why-unprobed", params: { name: .name } } end;
def targetChoices($targets; $ns): [ ($targets // [])[] | select(.namespace == $ns) | . + { class: targetClass } ] as $mine | { allowed: ([ $mine[] | select(.class == "ok") | .name ] | unique), excluded: ([ $mine[] | select(.class != "ok") | targetWhyKeyed as $k | { name, class, text: targetWhy, key: $k.key, params: $k.params } ] | sort_by(.name)) };
def targetNotices($c; $failed): (if $failed then [ { type: "warning", title: "The clusters could not be read", titleKey: "app.shared.target-health.notice-unread-title", paragraphs: [ { text: "No cluster could be offered. Try again, or ask a platform admin whether you may list clusters.", textKey: "app.shared.target-health.notice-unread-body" } ] } ] else [] end) + (($c.excluded | length) as $n | if $n == 0 then [] else [ { type: "warning", title: (if $n == 1 then "1 cluster is left out" else (($n | tostring) + " clusters are left out") end), titleKey: "app.shared.target-health.notice-excluded-title", titleParams: { n: $n }, paragraphs: ([ $c.excluded[0:8][] | { text: (.text + "."), textKey: .key, textParams: .params } ] + (if $n > 8 then [ { text: ("and " + (($n - 8) | tostring) + " more."), textKey: "app.shared.target-health.notice-more", textParams: { n: ($n - 8) } } ] else [] end)) } ] end);
{{- end -}}
