{{/* COPIED FROM helm/portal/templates/_placement.tpl so this chart can include the portal define it carries (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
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

  PLACED IS QUIET, always: an exception-only indicator, nothing to say, however old lastMirroredAt is. There is
  NO stale verdict here, deliberately: a RESTAction's result is cached by snowplow (a lazy L1 TTL of 3600 s, no
  resync), and when mirroring stops the Composition stops changing, so a verdict computed from jq `now` would
  read "fresh" for ever exactly when it matters. The age is the browser's: mirroredAt is the ISO time, which a
  Descriptions item with format: ago, or an {ago:<ISO>} token, writes live. The four problem states each have a
  plain label and a sentence, then the message verbatim; Pending, AnnotationIgnored and any state not known yet
  are the state's name and the message.

  Output of placementNote($placement; $cluster) (nothing in it reads the clock):
    known      the placement names a state;
    state      that state, as written;
    tone       "" (quiet), "problem" (red) or "info" (a state with no copy of its own);
    label      a short phrase, for a row's cluster cell and the Alert's title; "" when quiet;
    text       the sentence, with the message after it; "" when quiet;
    mirroredAt lastMirroredAt as the ISO time core-provider wrote, or "";
    show       there is something to say (label and text are not empty);
    untrusted  the status on the hub is not a current reading (a problem state), so a page says Unknown instead of the copy;
    down       the target is unreachable, which the pages already treat as a Down cluster.

  compositionPlace($cds; $tgs) — WHERE A COMPOSITION RUNS, one answer for every surface that counts or colours a composition by
  its cluster (the /clusters rows and tiles, the cluster detail, the dashboard's Needs-you and health tiles). Input: a composition
  object with `cd` and `cdNs` (the krateo.io/composition-definition-name and -namespace labels, "" when absent) and `placement`
  (status.placement or null); $cds the definitions the caller may list, as {name, ns, target} (target "" is a local one); $tgs the
  targets, as {name, ns, conn}. THE OWNER IS THE LABELS AND NOTHING ELSE (core-provider: the only owner reference there is; local
  definitions stamp them from the controller, remote ones from the release after 2.13.159, an ambiguous remote composition gets
  none by design). The composition is on the cluster its owner's targetRef names, in the owner's namespace, or on the hub when it has
  none. Without the labels it is on NO cluster ({owned: false}): never a guess by kind, and never a join of status.placement.target
  to a targetRef (two definitions of one namespace may share a target). Output: {owned, found, hub, ns, name, conn (Healthy, Down or
  Unknown, "" on the hub), down, untrusted}; `down` and `untrusted` read the placement when it names a state (placementNote) and the
  target's connection otherwise, as the /compositions rows do; `untrusted` also holds for an unowned composition whose placement
  says its status is stale, since that is a fact about the status, not an attribution.

  Defs only (no `#` comment lines: this is included into folded blocks): it opens a jq program in a filter
  block, never a single-quoted string.
*/}}
{{- define "portal.placementDefs" -}}
def placementEpoch: (if type == "string" then (sub("\\.[0-9]+"; "") | sub("(\\+00:?00)$"; "Z")) else "" end) | (fromdateiso8601? // null);
def placementNoteRaw($pl; $cluster): (if ($pl | type) == "object" then $pl else {} end) as $p | ($p.state // "") as $s | (($p.message // "") | if type == "string" then .[0:512] else "" end) as $m | ($cluster | if type == "string" and . != "" then . else (($p.target // "") | if type == "string" and . != "" then . else "the cluster" end) end) as $c | def say($base): $base + (if $m != "" then " " + $m else "" end); def note($tone; $label; $text; $untrusted): { known: true, state: $s, tone: $tone, label: $label, text: say($text), show: true, untrusted: $untrusted, down: ($s == "TargetUnreachable") }; if ($s | type) != "string" or $s == "" then { known: false, state: "", tone: "", label: "", text: "", show: false, untrusted: false, down: false } elif $s == "Placed" then { known: true, state: $s, tone: "", label: "", text: "", show: false, untrusted: false, down: false } elif $s == "TargetNotFound" then note("problem"; "Cluster not found"; ($c + " is not registered as a cluster on this platform."); true) elif $s == "TargetUnreachable" then note("problem"; "Cluster unreachable"; ($c + " cannot be reached, so this status may be out of date."); true) elif $s == "TargetNotSeeded" then note("problem"; "Blueprint not on cluster"; ("This blueprint has not been installed on " + $c + " yet."); true) elif $s == "MirrorFailing" then note("problem"; "Copy to cluster failing"; ("This platform cannot copy the composition to " + $c + ", so this status may be out of date."); true) else note("info"; $s; ($s + (if $m != "" then ":" else "." end)); false) end;
def placementNote($pl; $cluster): placementNoteRaw($pl; $cluster) | . + { mirroredAt: (if ($pl | type) == "object" and .known and ((($pl.lastMirroredAt // "") | placementEpoch) != null) then $pl.lastMirroredAt else "" end) };
def compositionPlace($cds; $tgs): . as $c | ($c.cd // "") as $cdn | ($c.cdNs // "") as $cdns | ([ ($cds | if type == "array" then . else [] end)[] | select(type == "object" and .name == $cdn and .ns == $cdns) ] | .[0]) as $d | placementNote($c.placement; ($d.target // "")) as $n | if $cdn == "" or $cdns == "" or $d == null then { owned: ($cdn != "" and $cdns != ""), found: false, hub: false, ns: "", name: "", conn: "", down: false, untrusted: $n.untrusted } else (($d.target // "")) as $t | (if $t == "" then "" else (([ ($tgs | if type == "array" then . else [] end)[] | select(type == "object" and .name == $t and .ns == $d.ns) ] | .[0].conn // "") | if . == "Healthy" or . == "Down" then . else "Unknown" end) end) as $conn | { owned: true, found: true, hub: ($t == ""), ns: $d.ns, name: $t, conn: $conn, down: (if $n.known then $n.down else ($conn == "Down") end), untrusted: (if $n.known then $n.untrusted else ($conn == "Down") end) } end;
{{- end -}}
