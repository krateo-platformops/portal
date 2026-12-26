{{/* The compositions the failed card may be about, for the two access stages of dashboard-guide: the newest one and the newest one with Ready=True, as
     {plural, namespace, name}, the rows from portal.compositionRows (the ones the caller may list and the ones shared with them by name), the plural of its kind and version taken from the served definitions (`crds`) and, for a caller who may list none of them, from the kinds found by discovery (`sharedKinds`, which carry the kind). One whose plural is unknown is left out.
     Only for a RESTAction that asks for the stages of dashboard.compositionStages (dashboard-guide does), because the rows are read through portal.compositionRows. */}}
{{- define "dashboard.firstTargets" -}}
. as $d
| ((($d.crds // []) | if type == "array" then . else [] end) + ((($d.sharedKinds // []) | flatten) | map(select(type == "object" and (.kind // "") != "")))) as $served
| [ ($d | {{ include "portal.compositionRows" . }}) | if type == "array" then . else [] end | .[] | objects ] as $all
| ($all | sort_by(.ts // "") | reverse) as $new
| ([ $new[] | select([ (.conditions // [])[] | select(.type == "Ready" and .status == "True") ] | length > 0) ] | first) as $ready
| [ ($new | first), $ready ] | map(select(. != null)) | unique_by([.ns, .name])
| map(. as $c | ((.av // "") | split("/") | .[1] // "") as $v
    | ([ $served[] | objects | select(.kind == $c.kind and .version == $v and $v != "") | .plural ] | first // "") as $p
    | select($p != "" and (.name // "") != "" and (.ns // "") != "")
    | { plural: $p, namespace: .ns, name: .name })
{{- end -}}

{{/* The compositions the caller is ASKED ABOUT for the right to change (mayPatchFirst): the same choices as dashboard.firstTargets (the newest, the newest Ready) plus the 50 newest,
     so a composition the caller may only read is known as such wherever the guide counts "your" compositions (a clear no leaves it out, no answer leaves it in). Beyond the 50
     newest there is no answer, and the guide counts those as it always did. Each is one `access` check, answered in memory from the caller's own RBAC. */}}
{{- define "dashboard.patchTargets" -}}
. as $d
| ((($d.crds // []) | if type == "array" then . else [] end) + ((($d.sharedKinds // []) | flatten) | map(select(type == "object" and (.kind // "") != "")))) as $served
| [ ($d | {{ include "portal.compositionRows" . }}) | if type == "array" then . else [] end | .[] | objects ] as $all
| ($all | sort_by(.ts // "") | reverse) as $new
| ([ $new[] | select([ (.conditions // [])[] | select(.type == "Ready" and .status == "True") ] | length > 0) ] | first) as $ready
| [ $new[:50][], ($new | first), $ready ] | map(select(. != null)) | unique_by([.ns, .name])
| map(. as $c | ((.av // "") | split("/") | .[1] // "") as $v
    | ([ $served[] | objects | select(.kind == $c.kind and .version == $v and $v != "") | .plural ] | first // "") as $p
    | select($p != "" and (.name // "") != "" and (.ns // "") != "")
    | { plural: $p, namespace: .ns, name: .name })
{{- end -}}
