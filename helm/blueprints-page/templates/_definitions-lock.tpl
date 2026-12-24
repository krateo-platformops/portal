{{/* COPIED FROM helm/marketplace-page/templates/_definitions-lock.tpl so blueprints-page can include marketplace.definitionsLockDefs (a define lives in the chart that declares it). Keep it byte-identical below this header: scripts/test-copied-helpers.py checks it. */}}
{{/*
  marketplace.definitionsLockDefs — whether CREATING an operator from its registered chart must wait for its definitions.

  An operator declares the kinds it needs (krateo.io/requires-crd) and the chart that provides them (krateo.io/definitions-chart, the first name),
  and that chart is installed BEFORE the operator. Registering the operator's chart works without them; CREATING the operator from it refuses.
  So the step that would fail is locked, and only that one, and only when a read says so clearly:
    missing   no kind of the declaration is found        -> locked
    partial   some kinds are found, some are not         -> locked
    found     every kind is found                        -> not locked
    unchecked a read failed for a reason other than "not found" (a refusal, a timeout) -> NOT locked: an unread kind proves nothing
    none      no declaration, or no definitions chart    -> not locked
  Definitions that are present but too old, or with no known version, count as found: the operator says so itself when it is created.
  A rule for every chart that declares requires-crd and definitions-chart; no chart is named here.

    definitionsLock($entry; $ops; $found; $err)
      $entry  the newest catalog entry of the chart being created (an object, or null/{} when the catalog has none)
      $ops    the operators index ({entries}), to tell whether the definitions chart has a page in the Marketplace
      $found  the names of the CRDs that were read and are Established
      $err    the errors of the CRD reads (any shape), read like the detail page reads them
      -> { state, lock, pack, packId, names }   lock is true only for missing and partial; packId is "" when the catalog has no entry for the pack
  Defs only, no single quote and no hash sign.
*/}}
{{- define "marketplace.definitionsLockDefs" -}}
def lockCsv($v): ($v | tostring | split(",") | map(gsub("^\\s+|\\s+$"; "") | ascii_downcase) | map(select(. != "")) | reduce .[] as $i ([]; if any(.[]; . == $i) then . else . + [$i] end));
def lockReadFailed($e): [ [$e] | flatten[] | select(. != null and . != "" and . != []) | (if type == "object" then ((((.code // 0) | tonumber?) // 0) == 404 or ((.reason // "") | tostring) == "NotFound" or ((.message // .error // "") | tostring | test("not found|\\b404\\b|could not find the requested resource|no matches for"; "i"))) else (tostring | test("not found|\\b404\\b|could not find the requested resource|no matches for"; "i")) end) ] | any(. == false);
def definitionsLock($entry; $ops; $found; $err):
  (($entry // {}) | if type == "object" then . else {} end) as $e
  | (($e.annotations // {}) | if type == "object" then . else {} end) as $a
  | (lockCsv($a["krateo.io/requires-crd"] // "") | map(select(test("^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$")))) as $names
  | ((($a["krateo.io/definitions-chart"] // "") | tostring | (split(",")[0] // "") | gsub("^\\s+|\\s+$"; ""))) as $pack
  | if ($names | length) == 0 or $pack == "" then { state: "none", lock: false, pack: $pack, packId: "", names: $names }
    else
      ([ $names[] | select(. as $n | (($found // []) | index($n)) == null) ]) as $absent
      | (if ($absent | length) == 0 then "found"
         elif lockReadFailed($err) then "unchecked"
         elif ($absent | length) == ($names | length) then "missing"
         else "partial" end) as $state
      | { state: $state, lock: ($state == "missing" or $state == "partial"), pack: $pack,
          packId: (if (([ (($ops // {}).entries // {}) | to_entries[] | select(.key == $pack or (.key | split("~")[0]) == $pack) | select(((((.value | map(objects) | .[0] // {}).annotations // {})["krateo.io/kind"] // "") == "definitions")) ] | length) > 0) then $pack else "" end),
          names: $names }
    end;
{{- end -}}
