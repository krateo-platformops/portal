{{/*
  THE DECLARED GATE (record rules 30 to 40, blueprint-rollout >= the guard of krateo-selfservice-blueprint #315): the critical actions a blueprint's chart
  declares, written by Register as `chart.gate` (a compact JSON array of capabilities) with `chart.resource` (the plural of the blueprint's own kind) and
  `chart.groups` (the CRDs the chart ships, "group/plural"), and carried by an approval as `approved.gate`, `approved.resource` and `approved.groups`.
  NO GATE IS ALL THREE KEYS ABSENT, or `chart.gate` = `[]` alone: both mean none, for every reader. The strings below are "" for none, and the caller writes the key only when it is
  not "" (and, on an approval, writes null, a merge-patch delete, when the record has none but the earlier approval had one). `[]` is written in one place, New version: a version
  without critical actions says so while the approved one has them, and the approval copies it.

    gateModel   the list the guard's string is built from, read from the chart's default values: each capability of `blueprintContract.capabilities[]` that
                has a `gate` ({label, operations[{group, resource, verbs}]}) gives {capability: its name, acr: its requiresAcr, label, operations, covers: its own
                `rules` as {groups: apiGroups, resources, verbs}}. (A chart with no `gate` has no gate.)
    gateString  the one string a gate has (key order capability, acr, label, operations[group, resource, verbs], covers[groups, resources, verbs]; capabilities
                sorted by capability, operations by group + "/" + resource, verbs and groups sorted; no spaces), built by hand and never with `tojson` of an object:
                the snowplow gojq sorts object keys, which would put `acr` before `capability`.
    gateRefusal the first rule a gate breaks, as one sentence for the author, or "": the form's refusals are the guard's own rules 30 to 35, 39 and 40, so
                nobody meets the guard first. Rule 34 needs the platform's levels: `$levels` is the list `gatedActionLevels` of the ConfigMap blueprint-rollout-settings, or null when it cannot be read (then the rule is not applied: a missing answer never blocks).
    gateBadShape  asked before gateModel reads the declaration (gateModel skips what has another shape): a shape that cannot be read refuses the chart.
    gateGroupsNamed  chart.groups is written only when an action names a kind the chart ships (rule 35); Register and New version share it.
  SORT ORDER: jq (and gojq) sort strings by code point, which for valid UTF-8 is the byte order the guard compares in (the test holds it to that).
  LENGTHS are counted in characters (an "e" with an accent is one), as the guard counts them.
*/}}
{{- define "blueprint.gateDefs" -}}
def gStr: if type == "string" then . else "" end;
def gArr: if type == "array" then . else [] end;
def gSorted: [ gArr[] | gStr ] | sort;
def gJoin(s): "[" + ([ s ] | join(",")) + "]";
def gStrings: gJoin(.[] | tojson);
def gOpKey: .group + "/" + .resource;
def gateString($g):
  if ($g | gArr | length) == 0 then "" else
  ($g | gArr | map({ capability: (.capability | gStr), acr: (.acr | gStr), label: (.label | gStr),
                     operations: (.operations | gArr | map({ group: (.group | gStr), resource: (.resource | gStr), verbs: (.verbs | gSorted) }) | sort_by(gOpKey)),
                     covers: (.covers | gArr | map({ groups: (.groups | gSorted), resources: (.resources | gSorted), verbs: (.verbs | gSorted) }) | sort_by([.groups, .resources, .verbs])) })
   | sort_by(.capability)) as $caps
  | gJoin($caps[]
          | "{\"capability\":" + (.capability | tojson) + ",\"acr\":" + (.acr | tojson) + ",\"label\":" + (.label | tojson)
            + ",\"operations\":" + gJoin(.operations[] | "{\"group\":" + (.group | tojson) + ",\"resource\":" + (.resource | tojson) + ",\"verbs\":" + (.verbs | gStrings) + "}")
            + ",\"covers\":" + gJoin(.covers[] | "{\"groups\":" + (.groups | gStrings) + ",\"resources\":" + (.resources | gStrings) + ",\"verbs\":" + (.verbs | gStrings) + "}") + "}") end;
def groupsString($groups): ($groups | gArr | map(gStr) | unique) | if length == 0 then "" else gStrings end;
def gateModel($vals):
  [ (($vals.blueprintContract // null) | objects | .capabilities // [] | gArr[] | objects | select((.gate | type) == "object")
     | { capability: (.name | gStr), acr: (.requiresAcr | gStr), label: (.gate.label | gStr),
         operations: (.gate.operations | gArr | map(objects | { group: (.group | gStr), resource: (.resource | gStr), verbs: (.verbs | gArr | map(gStr)) })),
         covers: (.rules | gArr | map(objects | { groups: (.apiGroups | gArr | map(gStr)), resources: (.resources | gArr | map(gStr)), verbs: (.verbs | gArr | map(gStr)) })) }) ];
def gateGroupsOf($crds; $own): [ ($crds | gArr)[] | objects | select((.group | gStr) != "" and (.group | gStr) != $own and (.plural | gStr) != "") | (.group + "/" + .plural) ] | unique;
def gateBadShape($vals):
  $vals.blueprintContract as $c
  | $c != null and (($c | type) != "object"
      or ($c.capabilities != null and (($c.capabilities | type) != "array"
          or any($c.capabilities[]; type != "object"
                 or (.gate != null and ((.gate | type) != "object"
                     or (.gate.operations != null and ((.gate.operations | type) != "array" or any(.gate.operations[]; type != "object")))))))));
def gateGroupsNamed($model; $groups):
  if any($model[].operations[]; (.group + "/" + (.resource | split("/")[0] // "")) as $r | ($groups | index($r)) != null) then groupsString($groups) else "" end;
def gateDup($xs): ([ $xs[] ] | length) != ([ $xs[] ] | unique | length);
def gateCovered($op; $verb; $covers):
  any($covers[]; ((.groups | index($op.group)) != null or (.groups | index("*")) != null)
                 and ((.resources | index($op.resource)) != null or (.resources | index("*")) != null
                      or any(.resources[]; . as $cr | endswith("/*") and ($op.resource | startswith($cr[0:-1]))))
                 and ((.verbs | index($verb)) != null or (.verbs | index("*")) != null));
def gLvl($a): (($a | capture(":loa:(?<n>[0-9]+)$")? | .n) // $a);
def gRf($k; $p; $t): { k: $k, p: $p, t: $t };
def gateRefusal($model; $levels; $resource; $groups):
  ["create", "update", "patch", "delete", "deletecollection", "connect"] as $legal
  | ["", "rbac.authorization.k8s.io", "admissionregistration.k8s.io", "apiextensions.k8s.io"] as $barred
  | (if ($resource | length) > 0 and ($resource | test("^[a-z0-9]{1,63}$") | not) then gRf("app.blueprint-onboarding.refuse.gate-resource-format"; { resource: $resource }; "The chart service named the blueprint resource " + ($resource | tojson) + ", which isn't lowercase letters and digits, 63 at most.") else empty end),
    (if ($groups | length) > 100 then gRf("app.blueprint-onboarding.refuse.gate-groups-count"; { count: ($groups | length) }; "The chart ships CRDs in " + ($groups | length | tostring) + " group/plural pairs. The most a gate allows is 100.") else empty end),
    (if ($model | length) == 0 then empty
     elif ($model | length) > 50 then gRf("app.blueprint-onboarding.refuse.gate-capabilities-count"; { count: ($model | length) }; "The chart declares " + ($model | length | tostring) + " gated capabilities. The most allowed is 50.")
     else empty end),
    (if ($model | length) > 0 and ($model | length) <= 50 and $resource != "" then
       ($model[] | . as $c | ("Capability " + ($c.capability | tojson)) as $n | { capability: $c.capability } as $cp
        | (if ($c.capability | length) == 0 then gRf("app.blueprint-onboarding.refuse.gate-capability-unnamed"; {}; "A capability of the gate has no name.") else empty end),
          (if ($c.label | length) < 1 or ($c.label | length) > 160 or ($c.label | test("[\"\\\\;\\x00-\\x1f\\x7f]")) then gRf("app.blueprint-onboarding.refuse.gate-label"; $cp; $n + ": the label of the gate must be 1 to 160 characters, without a double quote, a backslash, a semicolon or a line break.") else empty end),
          (if $levels != null and ($levels | index($c.acr)) == null then gRf("app.blueprint-onboarding.refuse.gate-level-ask-admin"; { level: gLvl($c.acr) }; "It needs a confirmation at level " + gLvl($c.acr) + ", which is not set up on this platform. Ask an administrator to set it up.") else empty end),
          (if ($c.operations | length) < 1 or ($c.operations | length) > 50 then gRf("app.blueprint-onboarding.refuse.gate-operations-count"; $cp; $n + ": the gate must name 1 to 50 operations.") else empty end),
          (if gateDup($c.operations | map(.group + "/" + .resource)) then gRf("app.blueprint-onboarding.refuse.gate-operation-twice"; $cp; $n + ": the gate names one operation twice.") else empty end),
          (if ($c.covers | length) < 1 or ($c.covers | length) > 100 then gRf("app.blueprint-onboarding.refuse.gate-covers-count"; $cp; $n + ": the capability needs 1 to 100 rules, so that the gate can be checked against what it grants.") else empty end),
          ($c.operations[] | . as $o | ($o.group + "/" + $o.resource) as $r | ($cp + { operation: $r }) as $op
           | (if ($barred | index($o.group)) != null or ($o.group | test("\\*")) or ($o.resource | test("\\*")) or $o.resource == "" then gRf("app.blueprint-onboarding.refuse.gate-forbidden"; $op; $n + ": a gate cannot name the core group, rbac.authorization.k8s.io, admissionregistration.k8s.io, apiextensions.k8s.io, or a * in a group or resource (" + ($r | tojson) + ").") else empty end),
             (if ($o.verbs | length) < 1 or ($o.verbs | length) > 6 or gateDup($o.verbs) then gRf("app.blueprint-onboarding.refuse.gate-verbs-count"; $op; $n + ": the verbs of " + ($r | tojson) + " must be 1 to 6, none twice.") else empty end),
             (if ([ $o.verbs[] | select(. as $v | $legal | index($v) == null) ] | length) > 0 then gRf("app.blueprint-onboarding.refuse.gate-verbs-illegal"; $op; $n + ": a gate can name only the verbs create, update, patch, delete, deletecollection and connect (" + ($r | tojson) + ").") else empty end),
             (($o.resource | split("/")[0]) as $base
              | if ($o.group == "composition.krateo.io" and ($base == $resource)) or (($groups | index($o.group + "/" + $base)) != null) then empty
                else gRf("app.blueprint-onboarding.refuse.gate-outside"; ($op + { resource: $resource }); $n + ": the gate names " + ($r | tojson) + ", which is neither its own kind (" + ("composition.krateo.io/" + $resource | tojson) + ") nor a CRD the chart ships.") end),
             ($o.verbs[] | . as $v | select(gateCovered($o; $v; $c.covers) | not) | gRf("app.blueprint-onboarding.refuse.gate-uncovered"; ($op + { verb: $v }); $n + ": the gate refuses " + $v + " on " + ($r | tojson) + ", but the capability does not grant it, so the gate could never apply."))))
     else empty end);
def gateFirstRefusal($model; $levels; $resource; $groups): ([ gateRefusal($model; $levels; $resource; $groups) ] | first // null);
{{- end }}
