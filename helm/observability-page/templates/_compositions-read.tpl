{{/* COPIED FROM helm/portal/templates/_compositions-read.tpl so this chart can include portal.compositionsRead (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/* portal.compositionsRead: did the page READ the compositions, as a value every page takes its "failed" from, instead of its own test of one or two error keys.
     The compositions are read twice (the list as the caller, then by name what only `get` reaches), in five steps whose errors each page used to look at differently:
     the by-name twin's error (sharedCompositions, sharedVersions, sharedKindsError) was ignored, so rows held only by name vanished (a shorter list, lower totals) and,
     with nothing else, the page said "none". Returns a jq object, to be bound with `as`:
       { state:  "ok"       every read answered;
                 "partial"  rows were found and a read failed: what shows may be a part of what exists;
                 "failed"   no row was found and a read failed: the page must say it could not read, never "none";
         errors: the errors that count (a list; for the by-name twin an answer that is only a 404 is a kind that is not served, not a failure),
         cause:  "" when ok, else the words readCause gives ("access was denied", "the read timed out", ...),
         slug:   "" when ok, else denied | unreachable | unexpected (readCauseSlug) }
     Needs the jq defs of portal.readFailureDefs in the same program. Arguments (all optional): `ctx` the dot, `errors` a list of the jq expressions of the error keys
     (default the five of the compositions family), `extra` more error expressions to count with them (the list adds the reads of the cluster each composition runs on), `rows` the jq expression of the rows found (default portal.compositionRows). */}}
{{- define "portal.compositionsRead" -}}
{{- $ctx := . -}}{{- $errs := list ".crdsError" ".allCompositionsError" "(.sharedVersionsError | if notServed(.) then null else . end)" "(.sharedKindsError | if notServed(.) then null else . end)" "(.sharedCompositionsError | if notServed(.) then null else . end)" -}}{{- $rows := "" -}}
{{- if hasKey . "ctx" -}}{{- $ctx = .ctx -}}{{- $errs = (.errors | default $errs) -}}{{- $rows = (.rows | default "") -}}{{- if .extra -}}{{- $errs = concat $errs .extra -}}{{- end -}}{{- end -}}
{{- if eq $rows "" -}}{{- $rows = (include "portal.compositionRows" $ctx) -}}{{- end -}}
(([ {{ join ", " $errs }} ] | map(select(. != null and . != [] and . != ""))) as $rdErrs | (({{ $rows }}) | if type == "array" then . else [] end | length) as $rdRows | { state: (if ($rdErrs | length) == 0 then "ok" elif $rdRows == 0 then "failed" else "partial" end), errors: $rdErrs, cause: ($rdErrs | errCause), slug: (if ($rdErrs | length) == 0 then "" else ($rdErrs | readCauseSlug) end) })
{{- end -}}
