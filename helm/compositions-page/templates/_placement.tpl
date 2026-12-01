{{/* COPIED FROM helm/portal/templates/_placement.tpl so this chart can include portal.placementDefs (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  portal.placementDefs — what a hub Composition's status.placement says about where it runs, read ONE way by
  every surface that shows a composition on a remote cluster: the /compositions rows and cards
  (restaction.compositions-list, chart portal) and the composition detail (restaction.composition-detail,
  chart compositions-page). A define lives in the chart that declares it, so this file is copied into
  compositions-page under a COPIED FROM header; scripts/test-copied-helpers.py keeps the copy byte-identical.

  THE CONTRACT (core-provider 2.13.155). A Composition of a REMOTE definition carries status.placement:
  { mode: Remote, target, state, message (at most 512), lastMirroredAt, observedGeneration }, written only
  by core-provider. state is one of Placed, Pending, TargetNotSeeded, TargetNotFound, TargetUnreachable,
  MirrorFailing, AnnotationIgnored. Pending and AnnotationIgnored are declared and not written yet, so they
  get NO special copy: the state's name and the message, as they are. A local composition carries no
  placement, and neither does one served by an older core-provider; for both, `known` is false and the
  caller keeps its own logic (the definition's target and the target's connection).

  PLACED IS QUIET: an exception-only indicator, nothing to say. A Placed composition whose lastMirroredAt is
  older than 15 minutes (core-provider's heartbeat is 5) is stale: "Status may be stale (last mirrored N min
  ago)". The other known states each have a plain label and a sentence, and then the message verbatim.

  Output of placementNote($placement; $cluster; $now), $now being `now`:
    known      the placement names a state;
    state      that state, as written;
    tone       "" (quiet), "problem" (red), "stale" (orange) or "info" (a state with no copy of its own);
    label      a short phrase, for a row's cluster cell and the Alert's title; "" when quiet;
    text       the sentence, with the message after it; "" when quiet. A time in it is a browser token,
               {ago:<ISO>}, which Alert, Paragraph, Tag and a card's description write as "22 minutes ago" in
               the browser: never a time formatted here, which snowplow would cache;
    plain      text without that time, for a surface that does not write tokens (a rail's hover text);
    mirroredAt lastMirroredAt as the ISO time core-provider wrote, or "": for a Descriptions item or a Table
               cell with format: ago;
    show       there is something to say (label and text are not empty);
    untrusted  the status on the hub is not a current reading, so a page says Unknown instead of the copy;
    down       the target is unreachable, which the pages already treat as a Down cluster.

  Defs only (no `#` comment lines: this is included into folded blocks): it opens a jq program in a filter
  block, never a single-quoted string.
*/}}
{{- define "portal.placementDefs" -}}
def placementEpoch: (if type == "string" then (sub("\\.[0-9]+"; "") | sub("(\\+00:?00)$"; "Z")) else "" end) | (fromdateiso8601? // null);
def placementNoteRaw($pl; $cluster; $now): (if ($pl | type) == "object" then $pl else {} end) as $p | ($p.state // "") as $s | (($p.message // "") | if type == "string" then .[0:512] else "" end) as $m | ($cluster | if type == "string" and . != "" then . else (($p.target // "") | if type == "string" and . != "" then . else "the cluster" end) end) as $c | def say($base): $base + (if $m != "" then " " + $m else "" end); def note($tone; $label; $text; $untrusted): { known: true, state: $s, tone: $tone, label: $label, text: say($text), show: true, untrusted: $untrusted, down: ($s == "TargetUnreachable") }; if ($s | type) != "string" or $s == "" then { known: false, state: "", tone: "", label: "", text: "", show: false, untrusted: false, down: false } elif $s == "Placed" then (($p.lastMirroredAt | placementEpoch) as $t | if $t != null and ($now - $t) > 900 then { known: true, state: $s, tone: "stale", label: "Status may be stale", text: ("Status may be stale (last mirrored {ago:" + $p.lastMirroredAt + "})"), show: true, untrusted: true, down: false } else { known: true, state: $s, tone: "", label: "", text: "", show: false, untrusted: false, down: false } end) elif $s == "TargetNotFound" then note("problem"; "Cluster not found"; ($c + " is not registered as a cluster on this platform."); true) elif $s == "TargetUnreachable" then note("problem"; "Cluster unreachable"; ($c + " cannot be reached, so this status may be out of date."); true) elif $s == "TargetNotSeeded" then note("problem"; "Blueprint not on cluster"; ("This blueprint has not been installed on " + $c + " yet."); true) elif $s == "MirrorFailing" then note("problem"; "Copy to cluster failing"; ("This platform cannot copy the composition to " + $c + ", so this status may be out of date."); true) else note("info"; $s; ($s + (if $m != "" then ":" else "." end)); false) end;
def placementNote($pl; $cluster; $now): placementNoteRaw($pl; $cluster; $now) | . + { plain: (.text | gsub(" \\(last mirrored \\{ago:[^}]*\\}\\)"; "")), mirroredAt: (if ($pl | type) == "object" and .known and ((($pl.lastMirroredAt // "") | placementEpoch) != null) then $pl.lastMirroredAt else "" end) };
{{- end -}}
