#!/bin/sh
# Computes the rules of the ClusterRole $ROLE from API discovery and writes them, read-only.
#   core group: the /api/v1 resources minus subresources, minus $DENY_CORE;
#   every other group of /apis minus $DENY_GROUPS: one rule per SERVED VERSION, with the top-level resources of
#   /apis/<group>/<version> (no subresource: no pods/exec-like GET), readable (get or list).
# Environment: ROLE, DENY_GROUPS (JSON array), DENY_CORE (JSON array), JOB (this Job's name, to mark it closing),
# WAIT_TRIES (optional: how many 2-second looks to give a CRD that is established but not yet in discovery, default 60).
#
# Several of these Jobs may run for a moment (the policy that starts them only starts one while none is open), so the
# write is an optimistic-concurrency replace: it carries the role's resourceVersion, and a stale writer is refused and
# reads again. The last event wins in two ways: this script does not finish while the CRDs it computed from have changed
# (it marks its Job closing, which tells the policy this Job no longer takes events, and THEN compares), and it does not
# write until every CRD that is established is served in discovery (a CRD that was just created is not served yet).
set -eu
: "${ROLE:?}" "${DENY_GROUPS:?}" "${DENY_CORE:?}" "${JOB:?}"
VERBS='["get","list","watch"]'
readable='[.resources[]? | select((.name | contains("/") | not) and ((.verbs // []) | (index("get") != null or index("list") != null)))]'

fingerprint() {
  # what the CRDs are now: name, uid, generation and whether established (any of them moving means: compute again)
  kubectl get customresourcedefinitions -o json | jq -c '[.items[] | [.metadata.name, .metadata.uid, .metadata.generation,
    ([.status.conditions[]? | select(.type == "Established") | .status] | first // "")]] | sort'
}

compute() {
  core=$(kubectl get --raw /api/v1 | jq -c --argjson deny "$DENY_CORE" "[$readable[] | .name | select(. as \$n | \$deny | index(\$n) | not)] | sort")
  rules=$(jq -nc --argjson core "$core" --argjson v "$VERBS" '[{apiGroups: [""], resources: $core, verbs: $v}]')
  gvs=$(kubectl get --raw /apis | jq -r --argjson deny "$DENY_GROUPS" '[.groups[] | select(.name as $n | $deny | index($n) | not) | .versions[].groupVersion] | sort[]')
  for gv in $gvs; do
    # an aggregated API that is down answers an error: it contributes nothing (as an empty list), the next run picks it up
    res=$(kubectl get --raw "/apis/$gv" 2>/dev/null | jq -c "[$readable[] | .name] | sort" 2>/dev/null)
    [ -n "$res" ] || res='[]'
    rules=$(jq -nc --argjson r "$rules" --arg g "${gv%%/*}" --argjson res "$res" --argjson v "$VERBS" \
      'if ($res | length) > 0 then $r + [{apiGroups: [$g], resources: $res, verbs: $v}] else $r end')
  done
  printf '%s' "$rules"
}

# every established CRD's group and plural (at a served version) must be in the rules, unless its group is denied
missing() {
  kubectl get customresourcedefinitions -o json | jq -r --argjson rules "$1" --argjson deny "$DENY_GROUPS" '
    [$rules[] | select(.apiGroups[0] != "") | {g: .apiGroups[0], r: .resources}] as $have
    | .items[]
    | select(any(.status.conditions[]?; .type == "Established" and .status == "True"))
    | select(.metadata.deletionTimestamp == null)
    | select(.spec.group as $g | $deny | index($g) | not)
    | .spec.group as $g | .spec.names.plural as $p
    | select([$have[] | select(.g == $g and (.r | index($p)))] | length == 0)
    | "\($g)/\($p)"'
}

write() {
  # the role as it is now, with its resourceVersion; the replace is refused if the role changed since (a concurrent writer)
  cur=$(kubectl get clusterrole "$ROLE" -o json)
  if [ "$(printf '%s' "$cur" | jq -c '.rules // []')" = "$1" ]; then echo "role $ROLE already current"; return 0; fi
  printf '%s' "$cur" | jq --argjson rules "$1" '.rules = $rules | del(.metadata.managedFields)' | kubectl replace -f -
}

while :; do
  before=$(fingerprint)
  attempt=0
  while :; do
    rules=$(compute)
    miss=$(missing "$rules")
    [ -z "$miss" ] && break
    attempt=$((attempt + 1))
    echo "established CRDs not yet served in discovery: $(echo $miss | tr '\n' ' ') (try $attempt)"
    [ "$attempt" -lt "${WAIT_TRIES:-60}" ] || { echo "giving up waiting for: $miss" >&2; exit 1; }
    sleep 2
  done
  n=0
  until write "$rules"; do
    n=$((n + 1)); [ "$n" -lt 10 ] || { echo "could not write $ROLE" >&2; exit 1; }
    sleep 1
  done
  # closing: from here the policy starts another Job for the next event; then look whether the CRDs moved meanwhile
  kubectl annotate job "$JOB" krateo.io/closing=true --overwrite >/dev/null
  after=$(fingerprint)
  [ "$after" = "$before" ] && { echo "done"; exit 0; }
  echo "CRDs changed while computing: again"
  kubectl annotate job "$JOB" krateo.io/closing=false --overwrite >/dev/null
done
