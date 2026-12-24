{{/*
  portal.marketplaceCreatesDefs: what a chart says it creates, read from its krateo.io/creates annotation, one `<count> <group>/<Kind>` line per kind
  (the core group, written `core/` by the publisher, is shown without it: `ConfigMap`, as Kubernetes and the composition page say)
  (charts PUBLISHING.md), stamped at publish and never authored. ONE reading for the Details page and the install form, so the two cannot disagree.

    createsRows($raw)        { n, kind } for every line that can be read, in the order written
    createsUnreadable($raw)  how many non-blank lines cannot be read (a line of the wrong form)

  An absent annotation is unknown (no rows, no unreadable lines). A PRESENT one with unreadable lines is an author's mistake and is said, never read as absent.
  Defs only, no single quote and no hash sign (the filter is folded).
*/}}
{{- define "portal.marketplaceCreatesDefs" -}}
def createsLines($raw): ($raw | tostring | split("\n") | map(gsub("^\\s+|\\s+$"; "")) | map(select(. != "")));
def createsRows($raw): [ createsLines($raw)[] | select(test("^[0-9]+ [^ ]+$")) | capture("^(?<n>[0-9]+) (?<kind>[^ ]+)$") | { n: (.n | tonumber), kind: (.kind | sub("^core/"; "")) } ];
def createsUnreadable($raw): ([ createsLines($raw)[] | select(test("^[0-9]+ [^ ]+$") | not) ] | length);
{{- end -}}
