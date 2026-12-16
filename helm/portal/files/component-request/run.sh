#!/bin/sh
# Carries out one ComponentRequest and writes the answer on it (status.phase Succeeded or Failed, status.message the first 200 characters of what
# kubectl said). Runs as the service account component-operator, which may patch Deployments in this namespace and write the status of requests.
# KIND restart|scale, TARGET the Deployment, REPLICAS (scale), REQUEST the request's name, NAMESPACE.
if [ "$KIND" = scale ]; then
  out=$(kubectl patch deployment "$TARGET" -n "$NAMESPACE" --type merge -p "{\"spec\":{\"replicas\":$REPLICAS}}" 2>&1)
else
  out=$(kubectl rollout restart deployment "$TARGET" -n "$NAMESPACE" 2>&1)
fi
rc=$?
if [ "$rc" -eq 0 ]; then
  phase=Succeeded
  msg=
else
  phase=Failed
  # one line, no quote or backslash: it goes into a JSON string
  msg=$(printf '%s' "$out" | head -c 200 | tr -d '"\\\n')
fi
kubectl patch componentrequest "$REQUEST" -n "$NAMESPACE" --subresource=status --type merge \
  -p "{\"status\":{\"phase\":\"$phase\",\"message\":\"$msg\"}}" || true
exit "$rc"
