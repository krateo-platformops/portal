{{/* COPIED FROM helm/portal/templates/_graph.tpl so this chart can include its define (a define lives in the chart that declares it; the dashboard's first-composition card and the compositions page share it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  compositions.graphDefs: THE RESOURCE GRAPH of a composition, drawn only when there is something true to draw.

  Two sources, in this order, and no graph when neither yields edges:
    1. DECLARED. A blueprint that wants a graph ships a ConfigMap labelled krateo.io/topology: "true" whose data key topology.json holds
       {nodes: [{id, label}], edges: [{from, to, relation}]}, and annotates each node's resources with krateo.io/topology-node: <id>. Both render with the
       composition, so the ConfigMap is among its managed resources and is read as the caller like any other. The content is JSON (jq has no YAML parser; the Builder generates it): a missing key, one that does not parse, names an edge's end that is no node, repeats a node id, or is over the caps, gives NO graph and a
       notice, never a half-true one.
    2. GENERIC REFERENCES. One walker, no per-kind code: in each managed child's spec it finds the shapes Kubernetes objects use to name a sibling
       (a key ending Ref or Refs holding {name[, kind, namespace]}, serviceName, secretName, claimName, a volume's configMap.name) and keeps an edge
       only when a sibling of that kind and name EXISTS among the resources already read. An edge points from the REFERRER to what it references (a Deployment to the ConfigMap it mounts).
       A selector (a Service's spec.selector, a NetworkPolicy's or PodDisruptionBudget's matchLabels) whose labels are all in a sibling workload's pod-template labels is an inferred
       edge from the selector's owner to that workload. Every managed resource is a node once there is a graph, edges or not. A kind the object states (roleRef, scaleTargetRef) is
       exact; a kind inferred from the field's name (secretKeyRef is a Secret) marks the edge `inferred`.
  Bounded: at most 50 references read per object, 60 nodes and 200 edges drawn.

  refCandidates: input a fetched object (the whole object); output [{name, ns, kind, inferred, key}].
  graphOf($objs; $rows): $objs the fetched objects as the resources stage shapes them ({rkind, rapi, rname, rns, refs, tnode, topo}), $rows the
  composition's rows (for each node's state). Output null (no graph) or {source, nodes: [{uid, kind, name, namespace, label, state, parents}], edges: [{from, to, inferred, relation}], notice}.
  A declared topology that cannot be read (missing, not JSON, wrong shape, a repeated id, over the caps, an edge to no node) does NOT hide real references: the graph is then the
  references graph (null when it has no edges) with notice "invalid" and `why` (missing, not-json, shape, repeated-id, too-big, unknown-node). Defs only: no single quote and no hash.
*/}}
{{- define "compositions.graphDefs" -}}
def refKindOf($key): ($key | sub("(KeyRef|Refs|Ref)$"; "")) | if . == "" then "" else (.[0:1] | ascii_upcase) + .[1:] end;
def refCandidates: [ (.spec // {}) | .. | objects | to_entries[] | . as $e
    | ( if (($e.key | type) == "string") and ($e.key | test("Refs?$")) then
          ( $e.value | (if type == "array" then .[] else . end) | select(type == "object" and ((.name // null) | type) == "string" and .name != "")
            | { name: .name, ns: ((.namespace // "") | tostring), kind: (if ((.kind // "") | tostring) != "" then (.kind | tostring) else refKindOf($e.key) end), inferred: (((.kind // "") | tostring) == ""), key: $e.key } )
      elif $e.key == "serviceName" and ($e.value | type) == "string" and $e.value != "" then { name: $e.value, ns: "", kind: "Service", inferred: true, key: $e.key }
      elif $e.key == "secretName" and ($e.value | type) == "string" and $e.value != "" then { name: $e.value, ns: "", kind: "Secret", inferred: true, key: $e.key }
      elif $e.key == "claimName" and ($e.value | type) == "string" and $e.value != "" then { name: $e.value, ns: "", kind: "PersistentVolumeClaim", inferred: true, key: $e.key }
      elif $e.key == "configMap" and ($e.value | type) == "object" and (($e.value.name // null) | type) == "string" and $e.value.name != "" then { name: $e.value.name, ns: "", kind: "ConfigMap", inferred: true, key: $e.key }
      else empty end ) ] | unique_by([.kind, .name, .ns]) | .[0:50];
def isLabelMap: type == "object" and length > 0 and all(.[]; type == "string");
def labelSelectors: if ([ (.spec? | objects | .template? | objects) ] | length) > 0 then []
    else [ ((.spec? | objects | .selector? // empty) | (if type == "object" and (has("matchLabels") | not) and (has("matchExpressions") | not) then . elif type == "object" then (.matchLabels? // empty) else empty end)),
           ((.spec? | objects | .podSelector? // empty) | if type == "object" then (.matchLabels? // empty) else empty end) ] | map(select(isLabelMap)) | unique | .[0:10] end;
def templateLabels: ([ (.spec? | objects | .template? | objects | .metadata? | objects | .labels?) ][0] // null) | if (. != null) and isLabelMap then . else null end;
def graphState($s): ({ healthy: "done", drift: "done", failed: "done", terminal: "done", notFound: "done", pending: "waiting", converging: "waiting", unread: "unreadable", noReadiness: "unknown", unknown: "unknown", notObserved: "unknown", readyNotSet: "unknown" }[$s] // "unknown");
def graphOf($objs; $rows):
  ($objs | map(select((.rkind // "") != "" and (.rname // "") != ""))) as $o
  {{/* EACH LIST IS SEARCHED ONCE: the rows, the objects by kind and name, and the pod-template labels are read into one object each (from_entries is linear; the key is
       the JSON text of an array, so no two names collide). A search of a list for every object grew with the square of the resources: 1,000 took 1.5 s. */}}
  | ($rows | reverse | map({ key: ([.name, .ns, .kind] | tojson), value: . }) | from_entries) as $rowBy
  | ($o | group_by([.rkind, .rname] | tojson) | map({ key: (.[0] | [.rkind, .rname] | tojson), value: . }) | from_entries) as $byKN
  | ([ $o[] | select((.tlabels // null) != null) ]) as $wl
  | ([ $wl[] | . as $w | ($w.tlabels | to_entries[]) | { key: ([.key, .value] | tojson), value: $w } ] | group_by(.key) | map({ key: .[0].key, value: map(.value) }) | from_entries) as $byLabel
  | def uidOf: "g:" + .rkind + "/" + (.rns // "") + "/" + .rname;
    def stateRowOf: . as $x | $rowBy[([$x.rname, ($x.rns // ""), $x.rkind] | tojson)];
    def stateOf: . as $x | ($rowBy[([$x.rname, ($x.rns // ""), $x.rkind] | tojson)].state // "unknown") | graphState(.);
    def exception: . as $x | ($rowBy[([$x.rname, ($x.rns // ""), $x.rkind] | tojson)].state // "") | if . == "failed" or . == "terminal" or . == "notFound" then "NotReady" elif . == "drift" then "NotSynced" else "" end;
    {{/* ONLY the composition's own managed children can be its topology: an object that is not one of $rows (managed) is never read, even if it carries the label, because
         two compositions can share a namespace. */}}
    {{/* THE REFERENCES GRAPH, always computed: it is the graph when no topology is declared, and the fallback when the declared one cannot be read (the author's mistake
         must not hide real references). Null when no reference reaches a sibling. */}}
    ( [ $o[] | . as $src | ((.refs // [])[]
          | . as $r | [ ($byKN[([$r.kind, $r.name] | tojson)] // [])[] | select(($r.ns == "" or .rns == $r.ns or (.rns // "") == "") and (uidOf != ($src | uidOf))) ] | .[0:1][]
          | { from: ($src | uidOf), to: uidOf, inferred: $r.inferred, relation: $r.key }),
        ((.sels // [])[] | . as $sel | (if ($sel | length) == 0 then $wl else ($sel | to_entries | .[0] | ($byLabel[([.key, .value] | tojson)] // [])) end)[] | select((uidOf != ($src | uidOf)) and (($src.rns // "") == "" or (.rns // "") == ($src.rns // ""))
                                                    and (. as $w | $sel | to_entries | all(. as $e | $w.tlabels[$e.key] == $e.value)))
          | { from: ($src | uidOf), to: uidOf, inferred: true, relation: "selector" }) ]
        | unique_by([.from, .to]) | .[0:200] ) as $edges
  | ( if ($edges | length) == 0 then null
      else ( [ $edges[] | .from, .to ] | unique ) as $used
        | ($used | map({ key: ., value: true }) | from_entries) as $usedBy
        | { source: "refs", notice: "", why: "", edges: $edges,
            nodes: ( ( [ $o[] | select($usedBy[uidOf] == true) ] + [ $o[] | select($usedBy[uidOf] != true) ] ) | map({ uid: uidOf, kind: .rkind, name: .rname, namespace: (.rns // ""), label: "", state: stateOf, exception: exception }) | .[0:60]
                     | map(. as $n | . + { parents: [ $edges[] | select(.to == $n.uid) | .from ] }) ) } end ) as $refg
    {{/* ONLY the composition's own managed children can be its topology: an object that is not one of $rows (managed) is never read, even if it carries the label, because
         two compositions can share a namespace. */}}
  | ( [ $o[] | select((.istopo // false) == true and ((stateRowOf) != null)) | (.topo // "") ][0] ) as $topoText
  | (if $topoText == null then null elif $topoText == "" then "bad" else (try ($topoText | fromjson) catch "bad") end) as $topo
  | if $topo == null then $refg
    else
      ( if $topoText == "" then { why: "missing" }
        elif $topo == "bad" then { why: "not-json" }
        elif ($topo | type) != "object" or (($topo.nodes // null) | type) != "array" or (($topo.edges // []) | type) != "array" then { why: "shape" }
        else ($topo.nodes | map(select(type == "object" and ((.id // null) | type) == "string" and .id != ""))) as $tn
          | ($tn | map(.id)) as $ids
          | if ($tn | length) != ($topo.nodes | length) then { why: "shape" }
            elif ($ids | unique | length) != ($ids | length) then { why: "repeated-id" }
            elif ($tn | length) > 60 or (($topo.edges // []) | length) > 200 then { why: "too-big" }
            elif any(($topo.edges // [])[]; . as $ed | ($ed | type) != "object" or (($ids | index($ed.from // "")) == null) or (($ids | index($ed.to // "")) == null)) then { why: "unknown-node" }
            else { tn: $tn, te: ($topo.edges // []) } end
        end ) as $ok
      | if $ok.why != null then (($refg // { source: "refs", edges: [], nodes: [] }) + { notice: "invalid", why: $ok.why })
        else
          ( $ok.tn | map(. as $n | ([ $o[] | select((.tnode // "") == $n.id) ]) as $mem
              | { uid: ("t:" + $n.id), kind: (($mem[0].rkind) // "Group"), name: ((($n.label // "") | tostring) | if . == "" then $n.id else . end), namespace: (($mem[0].rns) // ""),
                  label: (($n.label // "") | tostring), state: (if ($mem | length) == 0 then "unknown" else ([ $mem[] | stateOf ] | if any(. == "unreadable") then "unreadable" elif any(. == "waiting") then "waiting" elif any(. == "unknown") then "unknown" else "done" end) end),
                  exception: ([ $mem[] | exception | select(. != "") ] | .[0] // "") } ) ) as $nodes
          | { source: "topology", notice: "", why: "", nodes: ($nodes | map(. as $n | . + { parents: [ ($ok.te[] | select(("t:" + .to) == $n.uid) | ("t:" + .from)) ] })),
              edges: ($ok.te | map({ from: ("t:" + .from), to: ("t:" + .to), inferred: false, relation: ((.relation // "") | tostring) })) }
        end
    end;
{{- end -}}
