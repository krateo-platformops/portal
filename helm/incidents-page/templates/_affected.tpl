{{/*
  incidents.affectedDefs: the object an incident is about, read from observability.krateo.io/group, ONE place for the incident page and the list.

  alert-provider >= 0.2.110 writes the group as `key=value` pairs joined by ", " (k8s.namespace.name=example-team, k8s.pod.name=shop-web-0). A person reads
  "Pod shop-web-0 · Namespace example-team": the Kubernetes kind first, the name, then the Namespace; a key this table does not know stays as it
  is (key=value), after them. A string that is not all key=value pairs (a name written by hand, an older provider) comes back exactly as sent.
  The kind words are Kubernetes kinds, not prose, so the text needs no translation.

    affected($raw)   { text, href }: text as above ("" when blank); href the resource's page (/resources/<ns|cluster>/<group>/<version>/<plural>/<name>) when the
                     first known kind has a name and, for a namespaced kind, a namespace in the group; "" otherwise (no link is guessed)

    kindOfPlural($p)   the Kubernetes kind word of a known plural (pods -> Pod), else the plural as it is

  Defs only, no single quote and no hash sign (the filter is folded).
*/}}
{{- define "incidents.affectedDefs" -}}
def affKinds: { "k8s.pod.name": ["Pod", "core", "v1", "pods", true], "k8s.persistentvolumeclaim.name": ["PersistentVolumeClaim", "core", "v1", "persistentvolumeclaims", true],
                "k8s.deployment.name": ["Deployment", "apps", "v1", "deployments", true], "k8s.statefulset.name": ["StatefulSet", "apps", "v1", "statefulsets", true],
                "k8s.daemonset.name": ["DaemonSet", "apps", "v1", "daemonsets", true], "k8s.replicaset.name": ["ReplicaSet", "apps", "v1", "replicasets", true],
                "k8s.job.name": ["Job", "batch", "v1", "jobs", true], "k8s.cronjob.name": ["CronJob", "batch", "v1", "cronjobs", true],
                "k8s.node.name": ["Node", "core", "v1", "nodes", false] };
def kindOfPlural($p): ([ affKinds[] | select(.[3] == $p) | .[0] ][0]) // $p;
def affected($raw):
  ($raw | tostring | gsub("^\\s+|\\s+$"; "")) as $t
  | ($t | split(", ")) as $parts
  | if $t == "" or ($parts | all(test("^[A-Za-z0-9_.-]+=[^=]+$")) | not) then { text: $t, href: "" }
    else ([ $parts[] | capture("^(?<k>[^=]+)=(?<v>.*)$") ]) as $kv
      | ([ $kv[] | select(affKinds[.k] != null) ]) as $res
      | (([ $kv[] | select(.k == "k8s.namespace.name") ][0].v) // "") as $ns
      | ([ $kv[] | select(affKinds[.k] == null and .k != "k8s.namespace.name") ]) as $rest
      | { text: ([ ($res[] | affKinds[.k][0] + " " + .v), (if $ns != "" then "Namespace " + $ns else empty end), ($rest[] | .k + "=" + .v) ] | join(" · ")),
          href: (if ($res | length) == 0 then ""
                 else ($res[0] | affKinds[.k] as $a | .v as $n
                       | if $a[4] | not then "/resources/cluster/" + $a[1] + "/" + $a[2] + "/" + $a[3] + "/" + $n
                         elif $ns == "" then ""
                         else "/resources/" + $ns + "/" + $a[1] + "/" + $a[2] + "/" + $a[3] + "/" + $n end) end) } end;
{{- end -}}
