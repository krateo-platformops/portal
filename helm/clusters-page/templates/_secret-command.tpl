{{/* The command that creates the Secret a cluster is registered with, said ONCE for every place that tells the
     person how to prepare: the empty registry's checklist (markdown.clusters-empty-steps) and the register form's
     "Before you register" notice (restaction.cluster-register-formdef). The key is `kubeconfig`, the register form's
     default for the Secret key. The placeholders in angle brackets are the person's own names; nothing here
     is a real cluster. */}}
{{- define "clusters.secretCommand" -}}
kubectl create secret generic <cluster>-kubeconfig \
  --namespace <namespace> \
  --from-file=kubeconfig=./<cluster>.kubeconfig
{{- end -}}
