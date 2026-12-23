#!/usr/bin/env bash
# Proves, against a real API server (kind), what the edit form relies on for a text it hides: a merge patch that carries the
# form's payload WITHOUT that text leaves the stored value as it is; one that carries "" replaces it with "".
# Run on a disposable machine that has docker, kind and kubectl; nothing here touches another cluster.
set -euo pipefail
NAME=${NAME:-edit-hidden-text}
KUBECONFIG_FILE=$(mktemp)
export KUBECONFIG=$KUBECONFIG_FILE
trap 'kind delete cluster --name "$NAME" >/dev/null 2>&1 || true; rm -f "$KUBECONFIG_FILE"' EXIT
kind create cluster --name "$NAME" --kubeconfig "$KUBECONFIG_FILE" --wait 120s
cat <<'Y' | kubectl apply -f -
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata: {name: ks.composition.krateo.io}
spec:
  group: composition.krateo.io
  names: {kind: K, plural: ks}
  scope: Namespaced
  versions:
  - name: v1
    served: true
    storage: true
    schema:
      openAPIV3Schema:
        type: object
        properties:
          spec:
            type: object
            properties:
              pass: {type: string}
              port: {type: integer}
              db: {type: object, properties: {pw: {type: string}, user: {type: string}}}
Y
kubectl wait --for=condition=Established crd/ks.composition.krateo.io --timeout=60s
cat <<'Y' | kubectl apply -f -
apiVersion: composition.krateo.io/v1
kind: K
metadata: {name: x, namespace: default}
spec: {pass: invented-one, port: 80, db: {pw: invented-two, user: invented-three}}
Y
get() { kubectl get ks.composition.krateo.io x -o jsonpath="$1"; }
fail=0
kubectl patch ks.composition.krateo.io x --type merge -p '{"spec":{"port":81,"db":{"user":"invented-three"}}}' >/dev/null
[ "$(get '{.spec.pass}')" = invented-one ] && [ "$(get '{.spec.db.pw}')" = invented-two ] && [ "$(get '{.spec.port}')" = 81 ] \
  && echo "ok: a payload without the hidden texts leaves them as they were" || { echo "FAIL: a hidden text was changed by a payload that did not carry it"; fail=1; }
kubectl patch ks.composition.krateo.io x --type merge -p '{"spec":{"pass":"invented-four"}}' >/dev/null
[ "$(get '{.spec.pass}')" = invented-four ] && [ "$(get '{.spec.db.pw}')" = invented-two ] \
  && echo "ok: a typed text replaces its own value only" || { echo "FAIL: a typed text did not replace, or changed another"; fail=1; }
kubectl patch ks.composition.krateo.io x --type merge -p '{"spec":{"pass":""}}' >/dev/null
echo "info: a payload carrying an empty string sets the value to: [$(get '{.spec.pass}')] (so the form must not send an emptied text)"
exit $fail
