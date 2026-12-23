{{/* COPIED FROM helm/portal/templates/_composition-twin.tpl so this chart can include portal.twinMerge (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  portal.twinMerge: the rows of an AGGREGATE (a count, a placement, a per-registry number) read from a composition list stage, with the compositions
  a person holds only by name added.

  A page that counts or places compositions reads them with a `list` stage under a userAccessFilter. A person who holds `get` on one composition by name
  (a Role with resourceNames) is answered nothing by it, so the page would say "0" beside a composition they can open. The page carries
  a TWIN of the stage: the same read (same iterator, same path, same filter, the stage's own name replaced by <name>Shared) under `get` by name. It reads
  the same kinds as the list stage, so it adds exactly the reads the list stage makes (one per kind), never one per composition. This define is what a
  filter reads the rows from: the list rows, plus the twin's rows that the list did not reach, each composition once (matched by `key`).

    base    the jq expression for the list stage's rows (an array)
    shared  the jq expression for the twin's rows (an array)
    key     a jq expression, evaluated on one row, that names the composition (kind, namespace and name, or its uid)
  scripts/test-composition-sharing.py checks that a twin differs from its list stage only by name, verb, nameFrom and error key.
*/}}
{{- define "portal.twinMerge" -}}
(({{ .base }}) as $a | $a + [ ({{ .shared }})[] | select(({{ .key }}) as $k | ([ $a[] | {{ .key }} ] | index($k) | not)) ])
{{- end -}}
