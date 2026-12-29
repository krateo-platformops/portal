{{/* THE VALUES A PERSON TYPES FOR THE SANDBOX TEST (step 3), computed once for every widget that shows them: `sandboxValues` of blueprint-sandbox-values. What is stored and who
     may write it is _sandbox-values-contract.tpl; this file is the reading of it.

     It reuses what the Validate step already knows and does not compute it twice: `phNeedsOf`, the required inputs no value gives (the same paths the Validate alert lists, from the same include,
     `blueprint-onboarding.placeholderDefs`), over the chart's `valuesSchema`, its default `values` and its own `sandboxValues` (the answer of POST /inspect, here the stage `inspect`).

     WHY ITS OWN RESTACTION (blueprint-sandbox-values). The inspect answer is a POST, and a RESTAction that declares one is never pushed to an open page; and blueprint-onboard-state, which the Sandbox step follows live,
     must resolve the same with and without a render result (scripts/test-blueprint-onboard.py). The values panel needs the chart, so it reads this RESTAction, which holds the GETs it needs and the one POST, and the card
     places it only while no run is in flight.

     THE FORM'S SCHEMA is the chart's schema made drawable, by a rule over the schema and never over names:
       - a `$ref` into the schema's own `#/` is inlined (the Form does not follow one);
       - a property that is a CREDENTIAL (a string `format: password` or `writeOnly: true`, a list or map of them, or one inside the property) is not a field: the form never takes a credential;
       - a property the Form does not draw (a `oneOf`, `anyOf` or `allOf` anywhere in it, or a `$ref` too deep to follow) is not a field either;
       - both are listed in `locked` with the reason, so the page names them and sends the person to the chart's sandbox-values.yaml. Nothing is dropped silently.
       Everything else is left as the chart wrote it: the Form draws required inputs first and folds the rest.

     WHAT THE SAVED VALUES ARE CHECKED FOR, against the pinned version's schema, one problem per path: `type`, `enum`, `range`, `pattern` (the value is not valid: the test would refuse it), `left-over`
     (an input this version no longer has) and `credential` (a credential somebody wrote there another way: it is never shown, and not part of the form). Too large (over the contract's size) and unreadable
     (not a JSON map) are said on their own. The page knows nothing of which version the values were typed for (the platform stamps who, when and a hash, not the version), so the values are simply checked again against the pinned one.

     No single quote and no comment inside the jq, so it can sit in a YAML block. */}}
{{- define "blueprint-onboarding.sandboxValuesDefs" -}}
def svStr: (.type // "string") as $t | ($t == "string") or (($t | type) == "array" and (($t | index("string")) != null) and ($t | all(. == "string" or . == "null")));
def svSecret: type == "object" and svStr and (.format == "password" or .writeOnly == true);
def svRefOk($root): if type == "object" and has("$ref") then (((."$ref" | type) == "string") and (."$ref" | startswith("#/")) and ((. as $n | (try ($root | getpath($n."$ref"[2:] | split("/"))) catch null) | type) == "object") and ((phRef($root) | has("$ref")) | not)) else true end;
def svInline($root; $d): (if svRefOk($root) then phRef($root) else (del(."$ref", .properties, .items, .additionalProperties) + { "x-unresolved": true }) end) as $n | if ($n | type) != "object" then $n elif $d > 6 then ($n | del(.properties, .items, .additionalProperties)) + { "x-unresolved": true } else $n
  | (if (.properties | type) == "object" then .properties |= with_entries(.value |= svInline($root; $d + 1)) else . end)
  | (if (.items | type) == "object" then .items |= svInline($root; $d + 1) else . end)
  | (if (.additionalProperties | type) == "object" then .additionalProperties |= svInline($root; $d + 1) else . end) end;
def svWhy: if ([ .. | objects | select(svSecret) ] | length) > 0 then "credential" elif ([ .. | objects | select(has("oneOf") or has("anyOf") or has("allOf") or has("x-unresolved")) ] | length) > 0 then "choice" else null end;
def svDirect: if svSecret then "credential" elif (type == "object" and (has("oneOf") or has("anyOf") or has("allOf") or has("x-unresolved"))) then svWhy else null end;
def svForm($p): . as $n | (($n.properties // {}) | if type == "object" then . else {} end) as $pr
  | reduce ($pr | keys[]) as $k ({ props: {}, locked: [] };
      $pr[$k] as $c | ($c | svDirect) as $w0 | ($c | svWhy) as $w
      | if $w0 != null then .locked += [ { path: ($p + [$k]), why: $w0 } ]
        elif ($c.type == "object" and (($c.properties | type) == "object")) then ($c | svForm($p + [$k])) as $sub | .locked += $sub.locked | (if (($sub.schema.properties // {}) | length) > 0 then .props[$k] = $sub.schema else . end)
        elif $w != null then .locked += [ { path: ($p + [$k]), why: $w } ]
        else .props[$k] = $c end)
  | . as $acc | { locked: $acc.locked, schema: (($n | del(.properties, .required, .allOf, .anyOf, .oneOf, .not, .if, .then, .else, ."$defs", .definitions, ."$ref")) + { type: "object", properties: $acc.props, required: [ ($n.required // [])[] | strings | select(. as $r | $acc.props | has($r)) ] }) };
def svAt($sc; $path): reduce $path[] as $k ($sc; if type == "object" then (.properties[$k] // null) else null end);
def svTypeOk($s; $v): ($s.type // null) as $t | if $t == null then true else ([ $t ] | flatten | any(. as $x | if $x == "string" then ($v | type) == "string" elif $x == "integer" then (($v | type) == "number" and $v == ($v | floor)) elif $x == "number" then ($v | type) == "number" elif $x == "boolean" then ($v | type) == "boolean" elif $x == "array" then ($v | type) == "array" elif $x == "object" then ($v | type) == "object" elif $x == "null" then $v == null else true end)) end;
def svLeafBad($s; $v): if (svTypeOk($s; $v) | not) then "type"
  elif ((($s.enum // null) | type) == "array" and ((($s.enum | index($v)) // null) == null)) then "enum"
  elif (($v | type) == "number") and (((($s.minimum // null) | type) == "number" and $v < $s.minimum) or ((($s.maximum // null) | type) == "number" and $v > $s.maximum)) then "range"
  elif (($v | type) == "string") and (((($s.pattern // null) | type) == "string" and ((try ($v | test($s.pattern)) catch true) | not)) or ((($s.minLength // null) | type) == "number" and ($v | length) < $s.minLength) or ((($s.maxLength // null) | type) == "number" and ($v | length) > $s.maxLength)) then "pattern"
  else null end;
def svCheck($sc; $v; $p; $d): if $d > 7 or ($sc | type) != "object" then []
  elif ($v | type) == "object" and (($sc.properties | type) == "object") then [ ($v | keys[]) as $k | if ($sc.properties | has($k)) then svCheck($sc.properties[$k]; $v[$k]; $p + [$k]; $d + 1) elif (($sc.additionalProperties // null) | type) == "object" then svCheck($sc.additionalProperties; $v[$k]; $p + [$k]; $d + 1) elif ($sc.additionalProperties // null) == true then [] else [ { path: ($p + [$k]), why: "left-over" } ] end ] | add // []
  else (svLeafBad($sc; $v)) as $b | if $b == null then [] else [ { path: $p, why: $b } ] end end;
def svDiff($b): if . == $b then empty elif type == "object" and ($b | type) == "object" then (. as $o | ([ $o | keys[] as $k | ($o[$k] | svDiff($b[$k])) as $d | { key: $k, value: $d } ] | from_entries) | if . == {} then empty else . end) else . end;
def svKeep($sc): if type == "object" and (($sc.properties | type) == "object") then (. as $o | [ $sc.properties | keys[] as $k | select($o | has($k)) | { key: $k, value: ($o[$k] | svKeep($sc.properties[$k])) } ] | from_entries) else . end;
def svDrop($locked): . as $o | delpaths([ $o | paths | select(. as $q | $locked | any(.path as $c | $q[0:($c | length)] == $c)) ]);
def svLeaves($p): if type == "object" and length > 0 then (to_entries[] | .key as $k | .value | svLeaves($p + [$k])) else { path: $p, value: . } end;
def svText: if type == "string" then . else tojson end | if length > 60 then .[0:57] + "…" else . end;
def svPath: map(tostring) | join(".");
def svUnder($locked): . as $p | ([ $locked[] | select(.path as $q | ($p | length) >= ($q | length) and $p[0:($q | length)] == $q) ] | first // null);
{{- end }}
{{- define "blueprint-onboarding.sandboxValuesFilter" -}}
{{ include "blueprint-onboarding.placeholderDefs" . }}
{{ include "blueprint-onboarding.sandboxValuesDefs" . }}
{{ include "blueprint-onboarding.clearNoDef" . }}
def str: if type == "string" then . else "" end;
def cm($k): ([ (.[$k] // empty) | [ . ] | flatten | .[] | objects | select(.kind == "ConfigMap") ] | first // null);
def codes($e): [ $e | .[]? | objects | .code // empty ];
def approverRole:
  (cm("approverSettings") | (.data // {})) as $set
  | ((.groups // []) | if type == "array" then [ .[] | strings ] else [] end) as $mine
  | ((try (($set["approverGroups"] // "") | fromjson) catch null) | if type == "array" then [ .[] | strings ] else [] end) as $ap
  | ([ $ap[] | select(. as $g | ($mine | map(select(. == $g)) | length) > 0) ] | length > 0) as $is
  | (codes(.approverSettingsError) | index(403) != null) as $forb
  | if $is then "approver" elif $forb or ($ap | length) > 0 then "other" else "unknown" end;
((.name // "") | tostring) as $name
| ([ (.record // empty) | [ . ] | flatten | .[] | objects | select(.kind == "ConfigMap" and .metadata.name == ("blueprint-record-" + $name)) ] | first // null) as $rec
| clearNo(.mayCreateValues) as $noCreate
| { name: $name, username: ((.username // "") | str), denied: { createValues: $noCreate }, sandboxValues:
(if $rec == null then null else
    (($rec.data // {}) as $d
     | (($d["chart.version"] // "") | str) as $pv
     | (cm("sbxValues")) as $cmv
     | (($cmv == null) and ([ codes(.sbxValuesError)[] | select(. != 404) ] | length) > 0) as $refused
     | (cm("sbxCaps")) as $cap
     | ((($cap.data // {})["{{ include "blueprint-onboarding.sv.capKey" . }}"] // "") == "{{ include "blueprint-onboarding.sv.capValue" . }}") as $runnerReads
     | approverRole as $who
     | ((.inspect // null) | if type == "object" then . else {} end) as $vi
     | (($vi.valuesSchema // null) | type == "object" and (($vi.error // "") == "")) as $inspected
     | (if $inspected then ($vi.valuesSchema | svInline($vi.valuesSchema; 0)) else {} end) as $sc
     | (if $inspected then ($sc | svForm([])) else { schema: {}, locked: [] } end) as $form
     | (($vi.values // {}) | if type == "object" then . else {} end) as $defaults0
     | (($vi.sandboxValues // {}) | if type == "object" then . else {} end) as $file0
     | (($cmv.data // {})["{{ include "blueprint-onboarding.sv.key" . }}"] // null) as $raw
     | (if ($raw | type) == "string" then ($raw | utf8bytelength) else 0 end) as $bytes
     | ($bytes > {{ include "blueprint-onboarding.sv.maxBytes" . }}) as $tooLarge
     | (if ($raw | type) != "string" or $tooLarge then null else (try ($raw | fromjson) catch null) end) as $parsed
     | (($parsed | type) == "object") as $readable
     | ($cmv != null and ($raw | type) == "string" and ($raw | length) > 0) as $present
     | ($present and ($tooLarge or ($readable | not))) as $unreadable
     | (if $readable then $parsed else {} end) as $typed0
     | ([ $form.locked[] | select(.why == "credential") ]) as $credLocked
     | ($defaults0 | svDrop($credLocked)) as $defaults
     | ($file0 | svDrop($credLocked)) as $file
     | (($defaults * $file) | svDrop($form.locked) | svKeep($form.schema)) as $base
     | (($base | tojson | utf8bytelength) > {{ include "blueprint-onboarding.sv.maxBase" . }}) as $tooBig
     | ([ ($typed0 | [ paths(type != "object" or length == 0) ] | .[] | select(length > 0)) as $q | ($q | svUnder($credLocked)) | select(. != null) | .path ] | unique) as $credPaths
     | (reduce $credPaths[] as $q ($typed0; delpaths([ $q ]))) as $typed
     | (if $inspected then ([ svCheck($sc; $typed; []; 0)[] ] | map(select(.why != "left-over")) + [ svCheck($sc; $typed; []; 0)[] | select(.why == "left-over") ]) else [] end) as $issues
     | ($issues + [ $credPaths[] | { path: ., why: "credential" } ]) as $problems
     | (if $inspected then [ phNeedsOf($vi; ($file0 * $typed))[] | . as $n | { path: $n.path, text: ((svAt($sc; $n.path) // {}) | ((.title // .description // "") | tostring | if length > 120 then .[0:117] + "…" else . end)), locked: (($n.path | svUnder($form.locked)) | if . == null then "" else .why end) } ] | sort_by(.path) else [] end) as $needs
     | ((($cmv.metadata.annotations // {})["{{ include "blueprint-onboarding.sv.annSetBy" . }}"] // "") | str) as $by
     | ((($cmv.metadata.annotations // {})["{{ include "blueprint-onboarding.sv.annSetAt" . }}"] // "") | str) as $at
     | ((($cmv.metadata.annotations // {})["{{ include "blueprint-onboarding.sv.annSha" . }}"] // "") | str) as $sha
     | ([ $typed | svLeaves([]) | select(.path | length > 0) ]) as $tl
     | ([ ($file | svKeep($sc)) | svLeaves([]) | select(.path | length > 0) ]) as $fl
     | ([ ($defaults | svKeep($sc)) | svLeaves([]) | select(.path | length > 0) ]) as $dl
     | ([ $tl[] | . as $l | select(($base | getpath($l.path)) != $l.value) | { path: (.path | svPath), value: (.value | svText), source: "typed" } ]) as $fromTyped
     | ([ $fl[] | select(.path as $q | ($typed | getpath($q)) == null) | { path: (.path | svPath), value: (.value | svText), source: "file" } ]) as $fromFile
     | (($fromTyped + $fromFile) | sort_by(.path)) as $usedAll
     | ((($dl | length) - ([ $dl[] | select(.path as $q | (($typed | getpath($q)) != null) or (($file | getpath($q)) != null)) ] | length)) | if . < 0 then 0 else . end) as $fromDefaults
     | ([ $problems[] | select(.why | IN("type", "enum", "range", "pattern")) ] | length > 0) as $invalid
     | (([ $needs[] | select(.locked != "") ] | length > 0) or $tooBig) as $needsFile
     | (($form.schema.properties // {}) | length > 0) as $drawable
     | (if ($inspected | not) then "unknown"
        elif $refused then "read-refused"
        elif ($needs | length) > 0 and $needsFile then "needs-file"
        elif ($needs | length) > 0 and ($runnerReads | not) then "needs-no-runner"
        elif ($needs | length) > 0 then "needs"
        elif $unreadable or $tooLarge or ($problems | length) > 0 then "saved-problems"
        elif ($present and (($typed | length) > 0)) then "saved"
        else "none" end) as $status
     | ($inspected and ($needs | length) > 0) as $missing
     | ($runnerReads and $who == "approver" and $drawable and $inspected and ($tooBig | not) and ($refused | not)) as $canWrite
     | { inspected: $inspected, status: $status, who: $who, runnerReads: $runnerReads,
         needs: $needs, needsCount: ($needs | length), needsFile: $needsFile,
         locked: [ $form.locked[] | . as $l | $l + { required: (([ $needs[] | select(.path[0:($l.path | length)] == $l.path) ] | length) > 0), pathText: ($l.path | svPath) } ],
         form: { schema: $form.schema, initial: (if $tooBig then {} else ($base * ($typed | svDrop($form.locked) | svKeep($form.schema))) end), base: (if $tooBig then {} else $base end), drawable: $drawable, tooBig: $tooBig },
         saved: { present: $present, unreadable: $unreadable, tooLarge: $tooLarge, bytes: $bytes, by: $by, at: $at, sha: $sha, pinned: $pv, problems: ($problems | map(. + { pathText: (.path | svPath) })), count: ($tl | length) },
         used: { items: ($usedAll[0:20]), more: (($usedAll | length) - ([ $usedAll[0:20][] ] | length) + $fromDefaults), defaults: $fromDefaults },
         refused: $refused,
         blocked: (($refused | not) and ($missing or $invalid)),
         blockedWhy: (if $refused then "" elif $missing then (if $needsFile then "needs-file" elif ($runnerReads | not) then "needs-no-runner" else "needs" end) elif $invalid then "invalid" else "" end),
         can: { write: $canWrite, clear: ($runnerReads and $who == "approver" and $present and ($refused | not)) },
         write: { exists: ($cmv != null), name: ("{{ include "blueprint-onboarding.sv.prefix" . }}" + $name), namespace: "{{ include "blueprint-onboarding.sv.ns" . }}", resourceVersion: (($cmv.metadata.resourceVersion // "") | str) } })
  end) }
{{- end }}
