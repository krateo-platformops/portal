{{/* THE SECOND ROUTE TO A COMPOSITION'S VALUES SCHEMA, ONE DEFINITION for every RESTAction that reads it (composition-editdef, composition-values): the stage that reads the kind's own
     schema from the apiserver's OpenAPI, and the jq that turns the ConfigMap's answer or that schema into the schema a page may use. Both pages therefore decide the same way what
     is a secret: with no ConfigMap, a free text counts as secret (compositions.hideTextDefs). The stage waits on a stage named `jsonschema`, which the including RESTAction has. */}}
{{- define "compositions.openapiStage" -}}
{{/* THE FORM SCHEMA FROM KUBERNETES' OWN OPENAPI, only when the ConfigMap above gave none. A person who holds `get` on one composition by name cannot list the
     CompositionDefinitions, so the stage above never ran for them (or the ConfigMap is not theirs to read). The apiserver publishes every
     served CRD schema to every signed-in caller (/openapi/v3/apis/<group>/<version>, system:discovery): the composition kind's own schema,
     generated from the blueprint's values.schema.json. Read as the caller, no extra right. The iterator is empty (the step makes no call) when
     the ConfigMap was read, or no composition was found. */}}
- name: openapi
  dependsOn:
    name: jsonschema
    iterator: |
      {{- include "compositions.pickItem" . | nindent 6 }}
      .name as $n | .namespace as $ns
      | (pickItem([ {{ include "compositions.foundRows" . }}[]? | select((try (.metadata.name == $n and .metadata.namespace == $ns) catch false))
                    | {av: (.apiVersion // ""), k: (.kind // ""), n: .metadata.name, ns: .metadata.namespace,
                       paths: [ (.status.managed // [])[]? | .path? | strings ], v: .} ];
                  (.apiVersion // ""); (.kind // "")) | map(.v)[0] // {}) as $d
      | ((try (.jsonschema | if type == "object" then .data else null end | if type == "object" then .["values.schema.json"] else null end) catch null) // null) as $raw
      | (($d.apiVersion // "") | split("/")) as $gv
      | if $raw != null or ($gv | length) != 2 or $gv[0] != "composition.krateo.io" or ($gv[1] | test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$") | not) then []
        else [ { group: $gv[0], version: $gv[1] } ] end
  path: ${ "/openapi/v3/apis/" + .group + "/" + .version }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: openapiError
{{- end -}}

{{/* jq: routeSchema($raw; $openapi; $av; $kind) -> { fromOa, parsed }. $raw is the ConfigMap's values.schema.json (a JSON string, or null), $openapi the answer of the openapi stage,
     $av and $kind the composition's apiVersion and kind. `parsed` is the schema as an object ({} when no route gave one); `fromOa` is true when there was no ConfigMap, i.e. the schema
     (if any) is the cluster's copy, which carries no mark for a secret. Numbers become plain numbers (the encoder panics on json.Number). */}}
{{- define "compositions.schemaRouteDefs" -}}
def routeSchema($raw; $oa; $av; $kind):
  (if $raw != null then null
   else ([ (($oa // {}) | if type == "object" then (.components // {}) else {} end | if type == "object" then (.schemas // {}) else {} end | if type == "object" then .[] else empty end)
           | select((try (.["x-kubernetes-group-version-kind"] | any(.group == ($av | split("/")[0]) and .version == ($av | split("/")[1]) and .kind == $kind)) catch false))
           | .properties.spec? | select(type == "object") ][0] // null) end) as $fromOpenapi
  | { fromOa: ($raw == null),
      parsed: (if $raw != null then (try ($raw | fromjson | walk(if type == "number" then . + 0 else . end)) catch {})
               elif $fromOpenapi != null then (try ($fromOpenapi | walk(if type == "number" then . + 0 else . end)) catch {})
               else {} end) };
{{ include "compositions.onlyKnownDef" . }}
{{- end -}}

{{/* jq: onlyKnown($s) keeps of a composition's spec only the keys the (sanitized) schema names, walking the objects it describes. For a schema that is the cluster's copy the edit form
     (redact) shows nothing else, and neither may the Values card or the manifest: a key the schema does not name is not shown. */}}
{{- define "compositions.onlyKnownDef" -}}
def onlyKnown($s):
  if ($s | type) != "object" or type != "object" then .
  else (($s.properties // null) as $p
        | if ($p | type) != "object" then .
          else with_entries(.key as $k | select(($p[$k] | type) == "object") | .value |= onlyKnown($p[$k])) end) end;
{{- end -}}
