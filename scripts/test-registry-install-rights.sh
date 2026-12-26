#!/usr/bin/env bash
# The Marketplace registries feature installs with the rights of a fresh installation.
#
# A fresh install gives a composition's controller the ClusterRole of the published core-provider chart (CORE_PROVIDER_VERSION below,
# the one place to raise it). This applies that ClusterRole and its binding on a throwaway kind cluster and, as the controller's
# service account, checks for the registries feature, once with an empty marketplace.registries.credentialsNamespace and once with a set
# one that is not the release namespace:
#   - every Role and RoleBinding the feature renders is created (a Role may only grant what its writer holds, so this is where a right the
#     installation lacks shows);
#   - the controller can list Secrets in the namespace the CronJob guard asks about (the guard's own condition).
# Needs: kind, kubectl, helm, yq (v4), docker. Usage: scripts/test-registry-install-rights.sh
set -euo pipefail
CORE_PROVIDER_VERSION="${CORE_PROVIDER_VERSION:-2.13.177}"
CLUSTER="${KIND_CLUSTER_NAME:-portal-registry-rights}"
NS=krateo-system
SA="portals-v1-8-305"
CREDS=registry-credentials
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"
KUBECONFIG_FILE="$WORK/kubeconfig"
cleanup() { kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true; rm -rf "$WORK"; }
trap cleanup EXIT
k() { kubectl --kubeconfig "$KUBECONFIG_FILE" "$@"; }
FAILS=0
ok() { echo "ok   $1"; }
fail() { echo "FAIL $1"; FAILS=$((FAILS + 1)); }

# kind's own default node image, by digest, through Google's Docker Hub mirror: shared runners get 429 from
# Docker Hub. KIND_NODE_IMAGE overrides it locally.
KIND_NODE_IMAGE=${KIND_NODE_IMAGE:-mirror.gcr.io/kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5}
kind create cluster --name "$CLUSTER" --image "$KIND_NODE_IMAGE" --kubeconfig "$KUBECONFIG_FILE" --wait 120s >/dev/null
k create namespace "$NS" >/dev/null
k create namespace "$CREDS" >/dev/null
k create serviceaccount "$SA" -n "$NS" >/dev/null

helm template core-provider oci://ghcr.io/krateo-platformops/charts/core-provider --version "$CORE_PROVIDER_VERSION" --kube-version 1.36.0 -n "$NS" \
  | yq 'select(.kind=="ConfigMap" and .data["clusterrole.yaml"]) | .data["clusterrole.yaml"] + "\n---\n" + .data["clusterrolebinding.yaml"]' \
  | sed -e 's/{{ *\.resource *}}/portals/g' -e 's/{{ *\.apiVersion *}}/v1-8-305/g' -e 's/{{ *\.serviceAccount *}}/'"$SA"'/g' -e 's/{{ *\.saNamespace *}}/'"$NS"'/g' > "$WORK/cdc-rbac.yaml"
[ -s "$WORK/cdc-rbac.yaml" ] || { echo "FAIL the core-provider ClusterRole could not be rendered"; exit 1; }
k apply -f "$WORK/cdc-rbac.yaml" >/dev/null

cp -R "$ROOT/helm/portal" "$WORK/chart"
sed -i.bak 's/CHART_VERSION/0.0.0-dev/;s/APP_VERSION/0.0.0-dev/' "$WORK/chart/Chart.yaml"

AS=(--as "system:serviceaccount:$NS:$SA" --as-group system:serviceaccounts --as-group system:authenticated)
for CASE in empty set; do
  SETS=(--set marketplace.registries.enabled=true)
  LIST_NS="$NS"
  if [ "$CASE" = set ]; then SETS+=(--set "marketplace.registries.credentialsNamespace=$CREDS"); LIST_NS="$CREDS"; fi
  helm template portal "$WORK/chart" -n "$NS" "${SETS[@]}" --show-only templates/marketplace-registries.fetcher.yaml \
    | yq 'select(.kind=="Role" or .kind=="RoleBinding")' > "$WORK/rbac-$CASE.yaml"
  if k apply "${AS[@]}" -f "$WORK/rbac-$CASE.yaml" > "$WORK/apply-$CASE.out" 2>&1; then
    ok "credentialsNamespace $CASE: the Roles and bindings of the feature are created with the rights of a fresh installation"
  else
    cat "$WORK/apply-$CASE.out"; fail "credentialsNamespace $CASE: the feature's Roles and bindings could not be created"
  fi
  if [ "$(k auth can-i list secrets -n "$LIST_NS" "${AS[@]}")" = yes ]; then
    ok "credentialsNamespace $CASE: the controller can list Secrets in $LIST_NS (the CronJob guard's condition)"
  else
    fail "credentialsNamespace $CASE: the controller cannot list Secrets in $LIST_NS"
  fi
  if [ "$CASE" = set ]; then
    k get role marketplace-registry-fetcher-credentials -n "$CREDS" >/dev/null 2>&1 && ok "the Role that reads the credentials Secrets exists in $CREDS" || fail "no credentials Role in $CREDS"
  else
    k get role -A 2>/dev/null | grep -q marketplace-registry-fetcher-credentials && fail "an empty credentialsNamespace still rendered a Role that reads Secrets" || ok "an empty credentialsNamespace renders no Role that reads Secrets"
  fi
done
# The built-in catalog channel (its own ServiceAccount, write Role on exactly its ConfigMaps, and the read Role everyone signed in has) is created
# with the same rights, with the registries feature on AND off (the channel does not depend on that switch). Roles and bindings only, like above: the
# ServiceAccount, CronJob and Job are not in this static ClusterRole (the controller's rights for those come from the rules core-provider generates
# from the chart), so a Forbidden for them here would say nothing about a real installation.
for REG in true false; do
  : > "$WORK/rbac-parts-$REG.yaml"
  for F in marketplace-catalog-parts rbac.catalog-index-read; do
    helm template portal "$WORK/chart" -n "$NS" --set marketplace.registries.enabled=$REG --show-only "templates/$F.yaml" \
      | yq 'select(.kind=="Role" or .kind=="RoleBinding")' | { cat; echo '---'; } >> "$WORK/rbac-parts-$REG.yaml"
  done
  if k apply "${AS[@]}" -f "$WORK/rbac-parts-$REG.yaml" > "$WORK/apply-parts-$REG.out" 2>&1; then
    ok "registries.enabled=$REG: the catalog channel's Roles and bindings are created with the rights of a fresh installation"
  else
    cat "$WORK/apply-parts-$REG.out"; fail "registries.enabled=$REG: the catalog channel's Roles could not be created"
  fi
  k get role marketplace-catalog-parts-fetcher -n "$NS" >/dev/null 2>&1 && ok "registries.enabled=$REG: the channel's write Role exists" || fail "registries.enabled=$REG: no write Role"
done
[ "$FAILS" = 0 ] && echo "test-registry-install-rights: 0 failed" || { echo "test-registry-install-rights: $FAILS failed"; exit 1; }
