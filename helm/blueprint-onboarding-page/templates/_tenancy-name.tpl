{{/* COPIED FROM helm/portal/templates/_tenancy-name.tpl so blueprint-onboarding-page can include tenancy.nameOf and tenancy.nameDefs (a define lives in the chart that declares it). Keep it byte-identical below this header: scripts/test-copied-helpers.py. */}}
{{/*
  tenancy.nameOf: the jq expression that names a tenant, over a Namespace object: the annotation krateo.io/display-name (somebody set it on purpose), else the
  label krateo.io/tenant-user (the owner's username, which the onboarding policy writes), else "" (the caller then shows the namespace itself). ONE spelling,
  used wherever a tenant is named: the namespace menu, the scope lines, the Tenants card, the expose options. Takes the chart's context; no single quote in it.

  tenancy.displayAnnotation: the same, the annotation alone ("" when absent), for a tenant that spans several Namespaces: its name is read from the first Namespace by
  name that carries it, and a rename is written to that Namespace (or, when none carries it yet, to the first by name).

  tenancy.nameDefs: jq definitions for the filters that show a name from the Namespaces they read as `[{ns, name}]` (a plain list of names reads as no name):
    nsEntries($raw)            the Namespaces read, as [{ns, name}] whatever shape the step answered
    nsShown($ns; $entries)     what the page says for this namespace: its name, or the namespace when it has none; when another namespace carries the same
                               name, "name (namespace)", so the line says which one is meant
  This file is the source; dashboard-page, incidents-page, alerts-page and blueprint-onboarding-page carry a COPIED FROM copy (scripts/test-copied-helpers.py).
*/}}
{{- define "tenancy.nameOf" -}}
((.metadata.annotations // {})["krateo.io/display-name"] // (.metadata.labels // {})["krateo.io/tenant-user"] // "") | if type == "string" then . else "" end
{{- end -}}

{{- define "tenancy.displayAnnotation" -}}
((.metadata.annotations // {})["krateo.io/display-name"] // "") | if type == "string" then . else "" end
{{- end -}}

{{- define "tenancy.nameDefs" -}}
def nsEntries($raw): [ ($raw // [])[] | if type == "string" then { ns: ., name: "" } else { ns: (.ns // ""), name: (.name // "") } end ];
def nsShown($ns; $entries): ([ $entries[] | select(.ns == $ns) | .name ] | first // "") as $d | if $d == "" then $ns else (if ([ $entries[] | select(.name == $d) ] | length) > 1 then $d + " (" + $ns + ")" else $d end) end;
{{- end -}}
