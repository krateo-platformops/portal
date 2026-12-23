{{/*
  compositions.hideTextDefs: jq definitions, ONE place for the rule UNKNOWN COUNTS AS SECRET (composition-editdef, composition-detail).
  They are followed by an expression in the filter that includes them (a def takes no pipe after its last `;`). viewSpec($raw) is the one rule for a composition's own object: with its values schema (the blueprint's ConfigMap, a JSON string) the fields the schema marks secret (format password / writeOnly, also in lists and maps) are left out; with no readable schema every text is (redactBare). No `#` comment inside: a folded filter (>) joins lines.

  UNKNOWN COUNTS AS SECRET. The kind's OpenAPI schema (below) carries no mark for a secret (the CRD generator writes none), so when the schema comes from it
  every free text is treated as one: a string with no enum (also int-or-string and a field with no type) is marked writeOnly in the schema, loses its default and
  its VALUE here, in the answer, so the value never leaves this RESTAction. Numbers, booleans and enums keep their value. A list or a map that holds text at any
  depth is left out of the form entirely (a merge patch would replace the whole list with what the form carries) and is named in a notice. A text field that has
  a value is not required in this form: left empty it keeps its value, typed it replaces it. Never applied to a schema read from the ConfigMap, which says which
  fields are secret (format: password / writeOnly).
  The same rule with NO schema at all (the page has none to read): a string is text and goes, a list holding a string at any depth goes, a map or an object is
  walked; numbers, booleans and nulls stay. Used where a composition's own object is shown (the manifest) to a person who holds it by name only.
*/}}
{{- define "compositions.hideTextDefs" -}}
def tyset: (.type? // null) | if type == "string" then [.] elif type == "array" then . else [] end;
def isNum: (tyset | length > 0 and all(. == "integer" or . == "number" or . == "boolean" or . == "null"));
def isList: ((.type? // null) == "array");
def hasProps: (((.properties? // null) | type) == "object") and ((.properties | length) > 0);
def isGroup: hasProps;
def hasText:
  if type != "object" then true
  elif has("enum") then false
  elif isNum then false
  elif isList then ((.items? // {}) | hasText)
  elif hasProps then (([ .properties[] | hasText ] | any) or (if has("additionalProperties") then (.additionalProperties | if type == "object" then hasText else . != false end) else false end))
  elif (.type? // null) == "object" then (if has("additionalProperties") then (.additionalProperties | if type == "object" then hasText else . != false end) else true end)
  else true end;
def sanitize($v; $path):
  . as $self
  | ($self.properties // {}) as $props
  | reduce ($props | keys[]) as $k ({props: {}, left: [], hidden: 0, relax: []};
      ($props[$k]) as $c
      | ($v | if type == "object" then .[$k] else null end) as $cv
      | ($path + [$k]) as $p
      | if ($c | type) != "object" then .props[$k] = $c
        elif ($c | has("enum")) or ($c | isNum) then .props[$k] = $c
        elif ($c | isList) then (if ($c | hasText) then .left += [$p | join(".")] else .props[$k] = $c end)
        elif ($c | isGroup) then (($c | sanitize($cv; $p)) as $r | .props[$k] = $r.schema | .left += $r.left | .hidden += $r.hidden)
        elif ($c.type? // null) == "object" then (if ($c | hasText) then .left += [$p | join(".")] else .props[$k] = $c end)
        else (.props[$k] = (($c | del(.default)) + {writeOnly: true}) | .hidden += 1 | (if $cv != null then .relax += [$k] else . end))
        end)
  | . as $r
  | { schema: ($self | (if hasProps then .properties = $r.props else . end)
               | (if (.required? | type) == "array" then .required |= map(select(. as $q | (($r.relax | index($q)) == null) and (($r.props | has($q)) or (($props | has($q)) | not)))) | (if (.required | length) == 0 then del(.required) else . end) else . end)),
      left: $r.left, hidden: $r.hidden };
def redact($s):
  . as $v
  | if ($s | type) != "object" or ($v | type) != "object" then $v
    else ($s.properties // {}) as $props
      | $v | with_entries(select(.key as $k | ($props[$k] | type) == "object"))
      | with_entries(.key as $k | ($props[$k]) as $c
          | if ($c | has("enum")) or ($c | isNum) then .
            elif ($c | isList) or (($c.type? // null) == "object" and ($c | hasProps | not)) then (if ($c | hasText) then empty else . end)
            elif ($c | isGroup) then (.value |= redact($c))
            else empty end) end;

def textFree: if type == "string" then false elif type == "array" then all(.[]; textFree) elif type == "object" then all(.[]; textFree) else true end;
def redactBare:
  if type == "object" then
    with_entries(
      if (.value | type) == "string" then empty
      elif (.value | type) == "array" then (if (.value | textFree) then . else empty end)
      elif (.value | type) == "object" then (.value |= redactBare)
      else . end)
  else . end;

def hasGroup: ((.properties? // null) | type) == "object";
def probeOf: walk(if type == "string" and . != "" then "a" else . end);
def keepOrig($m; $p):
  if $m == $p then .
  elif type == "object" and ($m | type) == "object" and ($p | type) == "object"
  then (to_entries | map(. as $e | ($e.value | keepOrig($m[$e.key]; $p[$e.key])) as $v | {key: $e.key, value: $v}) | from_entries)
  elif type == "array" and ($m | type) == "array" and ($p | type) == "array" and length == ($p | length)
  then ([ range(0; length) as $i | (.[$i] | keepOrig($m[$i]; $p[$i])) ])
  else empty end;
def schemaOf($raw): (if ($raw | type) == "string" then (try ($raw | fromjson) catch null) else null end) | if type == "object" then . else null end;
def viewSpec($raw):
  . as $spec
  | if ($spec | type) != "object" then $spec
    else (schemaOf($raw) as $sch | if $sch == null then redactBare else maskBy($sch) end) end;
def formValues($raw):
  . as $spec
  | if ($spec | type) != "object" then $spec
    else (schemaOf($raw) as $sch | if $sch == null then redactBare else (probeOf as $p | keepOrig(($p | maskBy($sch)); $p)) end) end;
def relaxSecrets($v):
  if type != "object" then .
  else (.properties // {}) as $p | (if ($v | type) == "object" then $v else {} end) as $vv
    | ([ ((.required? // []) | arrays | .[]) | select(. as $k | (($p[$k] | type) == "object") and (($p[$k] | hasGroup) | not) and secretL(descs($p[$k]; $p[$k]; 0); $p[$k]; 0) and ($vv[$k] != null)) ]) as $drop
    | (if ($drop | length) > 0 then (.required |= map(select(. as $k | ($drop | index($k)) == null)) | (if (.required | length) == 0 then del(.required) else . end)) else . end)
    | (if hasGroup then (.properties |= with_entries(. as $e | .value = ($e.value | if hasGroup then relaxSecrets($vv[$e.key]) else . end))) else . end)
  end;
{{- end -}}
