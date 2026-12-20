#!/bin/sh
# Computes the rules of the ClusterRole $ROLE from API discovery and writes them, read-only.
#   core group: the /api/v1 resources minus subresources, minus $DENY_CORE;
#   every other group of /apis minus $DENY_GROUPS: one rule per SERVED VERSION, with the top-level resources of
#   /apis/<group>/<version> (no subresource: no pods/exec-like GET), readable (get or list).
# Environment: ROLE, NAMESPACE and DENY_CM (the ConfigMap holding DENY_GROUPS and DENY_CORE, JSON arrays, read at every pass so a change
# of the lists, even while this runs, is seen), JOB (this Job's name, deleted to close it),
# WAIT_TRIES (optional: how many 2-second looks to give a CRD that is established but not yet in discovery, default 60).
#
# A JOB IS OPEN UNTIL IT DELETES ITSELF. The policy that starts it creates one only when none is open, so an event that finds an
# open Job is covered by it, and one that does not starts a new Job (under the lowest free name, so a closed Job that still lingers
# does not hold it up). This script therefore deletes its own Job (the "closing" step, name-limited in RBAC) after it has written,
# and only THEN looks at the CRDs again: an event that found the Job open is older than that look and is seen by it; an event after
# the delete starts a new Job. The pod outlives its deleted Job for that last look (it ignores TERM and has a long grace period).
# If the CRDs moved, it computes again; a new Job may run beside it, which is harmless: the write carries the resourceVersion of
# the role as read BEFORE the discovery, so a writer whose view is older than another's is refused and computes again from scratch
# (it never retries what it computed). It also does not write until every CRD that is established is
# served in discovery (a CRD just created is not served yet).
# A Job that fails frees its name too (the next event must be able to start one), and says so on the role it could not compute
# (annotation krateo.io/compute-error, removed by the next successful write), because its pod goes with it.
trap '' TERM
LAST_ERR=""
finish() {
  rc=$?
  if [ "$rc" -ne 0 ]; then
    kubectl annotate clusterrole "$ROLE" "krateo.io/compute-error=exit $rc: $LAST_ERR" --overwrite >/dev/null 2>&1 || true
  fi
  kubectl delete job "$JOB" --ignore-not-found --wait=false >/dev/null 2>&1 || true
}
trap finish EXIT
die() { LAST_ERR="$*"; echo "$*" >&2; exit 1; }
set -eu
: "${ROLE:?}" "${NAMESPACE:?}" "${DENY_CM:?}" "${JOB:?}"
VERBS='["get","list","watch"]'
readable='[.resources[]? | select((.name | contains("/") | not) and ((.verbs // []) | (index("get") != null or index("list") != null)))]'

fingerprint() {
  # what the CRDs and the deny-lists are now: CRD name, uid, generation and whether established, and the resourceVersion of the
  # lists' ConfigMap (any of them moving means: compute again)
  kubectl get customresourcedefinitions -o json | jq -c '[.items[] | [.metadata.name, .metadata.uid, .metadata.generation,
    ([.status.conditions[]? | select(.type == "Established") | .status] | first // "")]] | sort'
  kubectl get configmap "$DENY_CM" -n "$NAMESPACE" -o jsonpath='{.metadata.resourceVersion}'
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
    | select(any(.spec.versions[]?; .served == true))
    | select(.spec.group as $g | $deny | index($g) | not)
    | .spec.group as $g | .spec.names.plural as $p
    | select([$have[] | select(.g == $g and (.r | index($p)))] | length == 0)
    | "\($g)/\($p)"'
}

write() {
  # $1 = the rules, $cur = the role as it was read at the START of this pass, with its resourceVersion: the replace is refused
  # if the role changed since (a concurrent writer), and then the caller computes again from scratch. A replace that changes
  # nothing changes nothing (no new resourceVersion), so a current role is not churned.
  printf '%s' "$cur" | jq --argjson rules "$1" '.rules = $rules | del(.metadata.managedFields) | del(.metadata.annotations["krateo.io/compute-error"])' | kubectl replace -f -
}

while :; do
  before=$(fingerprint)
  cur=$(kubectl get clusterrole "$ROLE" -o json)
  DENY_GROUPS=$(kubectl get configmap "$DENY_CM" -n "$NAMESPACE" -o jsonpath='{.data.DENY_GROUPS}')
  DENY_CORE=$(kubectl get configmap "$DENY_CM" -n "$NAMESPACE" -o jsonpath='{.data.DENY_CORE}')
  [ -n "$DENY_GROUPS" ] && [ -n "$DENY_CORE" ] || die "the deny-lists in ConfigMap $DENY_CM are empty or unreadable"
  attempt=0
  while :; do
    rules=$(compute)
    miss=$(missing "$rules")
    [ -z "$miss" ] && break
    attempt=$((attempt + 1))
    echo "established CRDs not yet served in discovery: $(echo $miss | tr '\n' ' ') (try $attempt)"
    [ "$attempt" -lt "${WAIT_TRIES:-60}" ] || die "giving up waiting for CRDs not served in discovery: $miss"
    sleep 2
  done
  if ! write "$rules"; then
    # another writer got there first: its view may be newer than ours, so do not write what we computed; compute again.
    # NO LIMIT on this, on purpose: a refusal means another writer changed the role, so the writers as a whole always advance, and
    # a Job that gave up here would leave the role short of what its own event asked for (nothing would start another Job).
    # The loop ends when a write is accepted; the Job's activeDeadlineSeconds is the only bound.
    echo "write refused (the role changed): again"
    continue
  fi
  # closing: from here the policy starts another Job for the next event; then look whether anything moved meanwhile
  kubectl delete job "$JOB" --ignore-not-found --wait=false >/dev/null
  after=$(fingerprint)
  [ "$after" = "$before" ] && { echo "done"; exit 0; }
  echo "the CRDs or the deny-lists changed while computing: again"
done
