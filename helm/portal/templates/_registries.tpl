{{/*
  registries.* — the Marketplace registry fetcher (templates/marketplace-registries.fetcher.yaml).

  registries.enabled — "true" when the feature is on. marketplace.registries is OPTIONAL in values, so every read goes through
  `default dict`.
*/}}
{{- define "registries.enabled" -}}
{{- if (((.Values.marketplace | default dict).registries) | default dict).enabled -}}true{{- end -}}
{{- end -}}

{{/* registries.values — the marketplace.registries map, with a dict when absent. */}}
{{- define "registries.values" -}}
{{- (((.Values.marketplace | default dict).registries) | default dict) | toYaml -}}
{{- end -}}

{{/*
  registries.container — the fetcher container, shared by the CronJob and the Jobs Kyverno generates. args: dict { ctx: $, mode: "all"|"one"|"probe", name: "<jq-free literal or empty>" }
  The script is mounted from the registry-fetcher ConfigMap. The Job's own environment names what to do; nothing is read from a
  shell variable the registry's data could set.
*/}}
{{- define "registries.image" -}}
{{- (include "registries.values" .ctx | fromYaml).fetcherImage -}}
{{- end -}}

{{/* registries.env — the fetcher's settings as container env entries (block YAML). */}}
{{- define "registries.env" -}}
{{- $r := include "registries.values" . | fromYaml -}}
- {name: NAMESPACE, value: {{ .Release.Namespace | quote }}}
- {name: INDEX_CONFIGMAP, value: {{ $r.indexConfigMapName | quote }}}
- {name: BUILTIN_CONFIGMAP, value: {{ ((.Values.marketplace | default dict).configMapName | default "blueprints-catalog-index") | quote }}}
- {name: CREDENTIALS_NAMESPACE, value: {{ ($r.credentialsNamespace | default "") | quote }}}
- {name: LISTED_ANNOTATION, value: {{ $r.listedAnnotation | quote }}}
- {name: LISTED_VALUE, value: {{ $r.listedValue | quote }}}
- {name: CREDENTIALS_CONFIGMAP, value: {{ $r.credentialsListConfigMapName | quote }}}
{{- end -}}

{{/* registries.envCel — the same entries as CEL map literals, for the Kyverno policy. */}}
{{- define "registries.envCel" -}}
{{- $r := include "registries.values" . | fromYaml -}}
{"name": dyn("NAMESPACE"), "value": dyn({{ .Release.Namespace | quote }})},
{"name": dyn("INDEX_CONFIGMAP"), "value": dyn({{ $r.indexConfigMapName | quote }})},
{"name": dyn("BUILTIN_CONFIGMAP"), "value": dyn({{ ((.Values.marketplace | default dict).configMapName | default "blueprints-catalog-index") | quote }})},
{"name": dyn("CREDENTIALS_NAMESPACE"), "value": dyn({{ ($r.credentialsNamespace | default "") | quote }})},
{"name": dyn("LISTED_ANNOTATION"), "value": dyn({{ $r.listedAnnotation | quote }})},
{"name": dyn("LISTED_VALUE"), "value": dyn({{ $r.listedValue | quote }})},
{"name": dyn("CREDENTIALS_CONFIGMAP"), "value": dyn({{ $r.credentialsListConfigMapName | quote }})}
{{- end -}}

{{/* registries.credentialsNamespace — the namespace of the registry credentials, "" for none (no private registry: the chart then renders no Role that reads Secrets). The render STOPS if */}}
{{/* it is set and is the release namespace (the fetcher's Role may read every Secret in it, so it must be a namespace of its own), or the cluster is older than Kubernetes 1.30. */}}
{{/* The two refusals (who may use the fetcher's service account, created-by) are the API server's own ValidatingAdmissionPolicy, which needs 1.30+: one rule, no second enforcer. */}}
{{- define "registries.credentialsNamespace" -}}
{{- $r := include "registries.values" . | fromYaml -}}
{{- if semverCompare "<1.30.0-0" .Capabilities.KubeVersion.Version -}}
{{- fail (printf "marketplace.registries needs Kubernetes 1.30 or later (ValidatingAdmissionPolicy and its authorizer), this cluster is %s. Turn marketplace.registries.enabled off or upgrade the cluster." .Capabilities.KubeVersion.Version) -}}
{{- end -}}
{{- $c := $r.credentialsNamespace | default "" -}}
{{- if and $c (eq $c .Release.Namespace) -}}
{{- fail (printf "marketplace.registries.credentialsNamespace is the release namespace (%s): use a namespace of its own that holds registry credentials and nothing else, because the fetcher may read every Secret in it, or leave it empty for no private registry. The identity that deploys this chart needs the right to list Secrets in that namespace (it decides who may change the fetcher's CronJob)." .Release.Namespace) -}}
{{- end -}}
{{- $c -}}
{{- end -}}

{{/* registries.podSpec — the pod spec (incl. service account) of a Job, CronJob or Pod, as a CEL expression over `object` or `oldObject` (the argument). */}}
{{- define "registries.podSpec" -}}
({{ . }}.kind == "Pod" ? {{ . }}.spec : ({{ . }}.kind == "Job" ? {{ . }}.spec.template.spec : {{ . }}.spec.jobTemplate.spec.template.spec))
{{- end -}}

{{/*
  registries.apiServerEgress — how the fetcher's NetworkPolicy lets it reach the API server, as {cidrs, ports}.

  An ipBlock never selects the node itself. Where the network treats the API server's address as the node (a managed cluster that runs a
  proxy to it on every node), an address rule, 0.0.0.0/0 included, never matches and the fetcher cannot write its results. `port` opens the
  API server's ports with no `to`, which does match. Such a rule reaches EVERY address on those ports, the metadata addresses this policy
  blocks included, so a port below 1024 (80, 443) is refused. The two forms are never mixed: a half-set choice fails the render.
*/}}
{{- define "registries.apiServerEgress" -}}
{{- $r := include "registries.values" . | fromYaml -}}
{{- $mode := $r.apiServerEgress | default "address" -}}
{{- $cidrs := $r.apiServerCidrs | default list -}}
{{- $ports := $r.apiServerPorts | default list -}}
{{- if not (has $mode (list "address" "port" "cilium")) -}}
{{- fail (printf "marketplace.registries.apiServerEgress is %q: use address, port or cilium." $mode) -}}
{{- end -}}
{{- if and (eq $mode "address") $ports -}}
{{- fail "marketplace.registries.apiServerPorts is set, but apiServerEgress is address, so the ports would be ignored. Set apiServerEgress to port, or leave apiServerPorts empty." -}}
{{- end -}}
{{- if and (eq $mode "cilium") $cidrs -}}
{{- fail "marketplace.registries.apiServerEgress is cilium, but apiServerCidrs is set too. Leave apiServerCidrs empty: Cilium finds the API server itself." -}}
{{- end -}}
{{- if and (eq $mode "port") (not $ports) -}}
{{- fail "marketplace.registries.apiServerEgress is port, but apiServerPorts is empty. Name the API server's port, for example [6443]." -}}
{{- end -}}
{{- if and (eq $mode "port") $cidrs -}}
{{- fail "marketplace.registries.apiServerEgress is port, but apiServerCidrs is set too. Leave apiServerCidrs empty: on such a cluster no address rule reaches the API server." -}}
{{- end -}}
{{- if eq $mode "port" -}}
{{- range $ports -}}
{{- $p := . | int -}}
{{- if or (lt $p 1024) (gt $p 65535) -}}
{{- fail (printf "marketplace.registries.apiServerPorts holds %v: a port-only rule opens the port to every address, cloud metadata included, so only ports from 1024 to 65535 are allowed." .) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- /* With cilium the NetworkPolicy stays as with address; the ports go to the CiliumNetworkPolicy alone (registries.ciliumApiServerPorts). */ -}}
{{- if eq $mode "cilium" }}{{ $ports = list }}{{ end -}}
{{- dict "cidrs" $cidrs "ports" $ports | toYaml -}}
{{- end -}}

{{/*
  registries.ciliumApiServerPorts — the ports of the fetchers' additional CiliumNetworkPolicy, comma separated; empty when none is rendered.

  Cilium's ipBlock does not match the cluster's own nodes or pods, so an API server there is never reached through the NetworkPolicy's address
  rule. The CiliumNetworkPolicy names it as the entity kube-apiserver. It only adds a permission. Rendered with the default (address, no
  apiServerCidrs) where the cluster serves the cilium.io/v2 kind, and always with apiServerEgress cilium, which fails without the kind.
*/}}
{{- define "registries.ciliumApiServerPorts" -}}
{{- $r := include "registries.values" . | fromYaml -}}
{{- $mode := $r.apiServerEgress | default "address" -}}
{{- $has := .Capabilities.APIVersions.Has "cilium.io/v2/CiliumNetworkPolicy" -}}
{{- if and (eq $mode "cilium") (not $has) -}}
{{- fail "marketplace.registries.apiServerEgress is cilium, but this cluster does not serve cilium.io/v2 CiliumNetworkPolicy. Use address or port." -}}
{{- end -}}
{{- if eq $mode "cilium" -}}
{{- $r.apiServerPorts | default (list 443 6443) | join "," -}}
{{- else if and $has (eq $mode "address") (not $r.apiServerCidrs) -}}
443,6443
{{- end -}}
{{- end -}}


{{/*
  registries.egress — the egress rules of a fetcher NetworkPolicy, as list items (put them under `egress:`). args: dict { ctx: $, ports: [ints], noOutside: bool }. noOutside leaves out the last rule: DNS and the API server only.
  Rule 1: DNS (the cluster DNS pods, the node-local DNS pods, dns.cidrs). Rule 2: the API server (registries.apiServerEgress). Last rule: every address
  outside the blocked ranges (the cloud metadata addresses 169.254.0.0/16, 100.100.100.200, 168.63.129.16, fd00:ec2::254, fe80::/10, and blockedCidrs),
  on every port, or only on `ports` when given. The registries' policy gives none (a registry may listen on any port); the built-in catalog's gives
  the one port of its address. Each blocked range goes in the ipBlock of its OWN address family (an IPv6 range under 0.0.0.0/0 is refused).
*/}}
{{- define "registries.egress" -}}
{{- $ctx := .ctx -}}
{{- $r := include "registries.values" $ctx | fromYaml -}}
{{- $dns := $r.dns | default dict -}}
{{- $v4 := list "169.254.0.0/16" "100.100.100.200/32" "168.63.129.16/32" -}}
{{- $v6 := list "fe80::/10" "fd00:ec2::254/128" -}}
{{- range ($r.blockedCidrs | default list) -}}
{{- if contains ":" . -}}{{ $v6 = append $v6 . }}{{ else }}{{ $v4 = append $v4 . }}{{ end -}}
{{- end }}
  - to:
    {{- range $sel := (list ($dns.podLabels | default (dict "k8s-app" "kube-dns")) ($dns.nodeLocalPodLabels | default (dict "k8s-app" "node-local-dns"))) }}
    - namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: {{ $dns.namespace | default "kube-system" | quote }}
      podSelector:
        matchLabels:
          {{- range $k, $v := $sel }}
          {{ $k | quote }}: {{ $v | quote }}
          {{- end }}
    {{- end }}
    {{- range ($dns.cidrs | default list) }}
    - ipBlock:
        cidr: {{ . | quote }}
    {{- end }}
    ports:
    - {port: {{ $dns.port | default 53 }}, protocol: UDP}
    - {port: {{ $dns.port | default 53 }}, protocol: TCP}
  {{- $api := include "registries.apiServerEgress" $ctx | fromYaml }}
  {{- if $api.cidrs }}
  - to:
    {{- range $api.cidrs }}
    - ipBlock:
        cidr: {{ . | quote }}
    {{- end }}
  {{- end }}
  {{- if $api.ports }}
  - ports:
    {{- range $api.ports }}
    - {port: {{ . | int }}, protocol: TCP}
    {{- end }}
  {{- end }}
  {{- if not .noOutside }}
  - to:
    - ipBlock:
        cidr: 0.0.0.0/0
        except:
        {{- range $v4 | uniq }}
        - {{ . | quote }}
        {{- end }}
    - ipBlock:
        cidr: ::/0
        except:
        {{- range $v6 | uniq }}
        - {{ . | quote }}
        {{- end }}
  {{- if .ports }}
    ports:
    {{- range .ports }}
    - {port: {{ . | int }}, protocol: TCP}
    {{- end }}
  {{- end }}
  {{- end }}
{{- end -}}

{{/*
  THE BUILT-IN CATALOG's fetcher (marketplace-catalog-parts.yaml) is independent of marketplace.registries.enabled: that switch governs only
  ADDITIONAL registries. portal.catalogPartsEnabled — "true" unless marketplace.source=external (there the catalog step reads the live channel itself).
  portal.catalogPartsEnv — the entries the built-in run needs on top of registries.env (which carries the namespace and the snapshot's name).
  BLUEPRINTS_REPO_BASE is empty when marketplace.liveIndex is false (air-gapped): then nothing outside the cluster is asked.
  portal.catalogPartsPort — the port of that address (443 for https, 80 for http, or the one written in it), the only port its pods may open.
*/}}
{{- define "portal.catalogPartsEnabled" -}}
{{- if ne (((.Values.marketplace | default dict).source) | default "configmap") "external" -}}true{{- end -}}
{{- end -}}
{{- define "portal.catalogPartsEnv" -}}
- {name: CATALOG_PART_NAMES, value: {{ include "portal.catalogPartNames" . | fromYamlArray | join " " | quote }}}
- {name: CATALOG_LIST_NAME, value: {{ include "portal.catalogListName" . | quote }}}
- {name: CATALOG_PART_JQ, value: {{ include "portal.catalogPartJq" . | quote }}}
- {name: BLUEPRINTS_REPO_BASE, value: {{ if include "portal.catalogLiveEnabled" . }}{{ printf "%s/charts/blueprints" (include "portal.blueprintsServerUrl" .) | quote }}{{ else }}""{{ end }}}
{{- end -}}
{{- define "portal.catalogPartsPort" -}}
{{- $u := urlParse (include "portal.blueprintsServerUrl" .) -}}
{{- if contains ":" $u.host -}}{{ $u.host | splitList ":" | last }}{{- else if eq $u.scheme "http" -}}80{{- else -}}443{{- end -}}
{{- end -}}

{{/* The pod template (metadata and spec) of the built-in catalog fetcher: the CronJob and the first-fill Job use the same one. */}}
{{- define "portal.catalogPartsPod" }}
metadata:
  labels:
    app.kubernetes.io/name: marketplace-catalog-parts
spec:
  serviceAccountName: marketplace-catalog-parts
  restartPolicy: Never
  securityContext:
    runAsNonRoot: true
    runAsUser: 65532
    seccompProfile: {type: RuntimeDefault}
  containers:
  - name: fetch
    image: {{ .image | quote }}
    command: [/bin/sh, /scripts/registry-fetch.sh]
    env:
    - {name: MODE, value: builtin}
    {{- .env | nindent 4 }}
    resources:
      {{- toYaml (.resources | default dict) | nindent 6 }}
    securityContext:
      allowPrivilegeEscalation: false
      readOnlyRootFilesystem: true
      capabilities: {drop: [ALL]}
    volumeMounts:
    - {name: scripts, mountPath: /scripts, readOnly: true}
    - {name: tmp, mountPath: /tmp}
  volumes:
  - name: scripts
    configMap: {name: marketplace-registry-fetcher-script}
  - name: tmp
    emptyDir: {medium: Memory, sizeLimit: {{ .tmp | quote }}}
{{- end }}

