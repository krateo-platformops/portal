{{/* COPIED FROM helm/portal/templates/_secret-mask.tpl so this chart can include portal.secretMask (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps the code below byte-identical to the source. */}}
{{/*
  portal.secretMask: the jq definitions that hide a secret setting. A schema node is SECRET when it has format password or writeOnly (the frontend's own rule,
  utils/secretFields.ts), when one of its oneOf/anyOf/allOf/then/else branches is, or when the items of an array or the values of a map are; a `$ref` into the
  schema's own definitions ($defs, definitions) is followed. maskBy($schema) walks a value with its schema and replaces what is secret by the mask, a whole array
  or map of secrets at once. EVERY DESCRIPTION OF A KEY COUNTS: where the same key is described in several places (properties, each oneOf/anyOf/allOf/then/else branch at any depth, a `$ref` target) the
  value is hidden if ANY of them is secret, and it is walked with ALL of them together, never the first only; a key is undeclared only when none of them names it; a description that cannot be read (a `$ref` that cannot be followed, or nested too deep) makes the text under it hidden, whatever the other descriptions say.
  UNKNOWN COUNTS AS SECRET: a key the schema does not describe (not in properties, not in a branch's properties, no additionalProperties
  schema; a node that only says x-kubernetes-preserve-unknown-fields describes nothing) has its TEXT hidden at any depth (maskText: strings only, numbers, booleans and
  null stay); where the schema declares free keys with additionalProperties as a schema, that schema decides. A `$ref` that cannot be followed describes nothing.
  ONE EXCEPTION, by exact name: the ten keys the composition controller writes itself under the spec's top-level `global` stay as they are, schema or not
  (only when the schema does not describe that key and the value is plain text, a number or true/false; compositionApiVersion, compositionGroup, compositionId, compositionInstalledVersion, compositionKind, compositionName, compositionNamespace,
  compositionResource, gracefullyPaused, krateoNamespace): names, namespaces, a uid, versions and "true"/"false", set by the controller, never typed by a person.
  Source: plumbing helm/utils/values.go, func (v Values) InjectGlobalValues (krateo-platformops/plumbing v1.138.1, the version composition-dynamic-controller
  pins in go/composition-dynamic-controller/go.mod); the controller's values win over a user key of that name. Every OTHER key under global (global.postgresql.auth...)
  is masked like anywhere else.
  maskTop($schema) does this for a whole custom resource and leaves apiVersion, kind and metadata alone. secretDeep($schema) says whether a node holds a secret
  anywhere below it. maskAll masks every non-empty value (used when no schema could
  be read, because then nothing tells a secret from another setting; nothing is guessed from a field's name). maskEnv hides the literal `value` of every entry of an `env` list, anywhere in an object (a Pod's containers, a workload's template, an agent's deployment): a value typed there is where a password sits, and a `valueFrom` is only a reference and stays. The value never leaves the filter.
  Defined ONCE here; the Manifest card and the Values card of a composition (chart compositions-page) and the manifest of any resource (chart resources-page) use
  it through a copy under a COPIED FROM header, which scripts/test-copied-helpers.py keeps byte-identical. It emits jq `def`s, each ended by `;`.
*/}}
{{- define "portal.secretMask" -}}
def maskAll: if type == "object" then map_values(maskAll) elif type == "array" then map(maskAll)
             elif . == null or . == "" then . else "\u2022\u2022\u2022\u2022\u2022\u2022" end;
def maskText: if type == "object" then map_values(maskText) elif type == "array" then map(maskText)
              elif type == "string" and . != "" then "\u2022\u2022\u2022\u2022\u2022\u2022" else . end;
def deref($n; $r; $d):
  if ($n | type) != "object" or (($n["$ref"] | type) != "string") then $n
  elif ($n["$ref"] | startswith("#/") | not) or $d > 12 then {"x-unresolved": true}
  else ($n["$ref"] | ltrimstr("#/") | split("/") | map(gsub("~1"; "/") | gsub("~0"; "~"))) as $p
       | (try ($r | getpath($p)) catch null) as $t
       | if ($t | type) == "object" then deref(($n | del(.["$ref"])) + $t; $r; $d + 1) else {"x-unresolved": true} end
  end;
def unread($ds): any($ds[]; .["x-unresolved"] == true);
def descs($n; $r; $d):
  deref($n; $r; 0) as $x
  | if ($x | type) != "object" then []
    elif $x["x-unresolved"] == true or $d > 8 then [{"x-unresolved": true}]
    else [$x] + ([ ($x | (.oneOf, .anyOf, .allOf) | arrays | .[] | objects), ($x | (.then, .else) | objects) | descs(.; $r; $d + 1) ] | add // []) end;
def childDescs($ds; $k; $r):
  ([ $ds[] | .properties | objects | .[$k]? | objects | descs(.; $r; 0) ] | add // []) as $p
  | (if ($p | length) > 0 then $p else ([ $ds[] | .additionalProperties | objects | descs(.; $r; 0) ] | add // []) end)
    + (if unread($ds) then [{"x-unresolved": true}] else [] end);
def itemDescs($ds; $r): [ $ds[] | .items | objects | descs(.; $r; 0) ] | add // [];
def secretL($ds; $r; $d):
  $d < 10 and (any($ds[]; .format == "password" or .writeOnly == true)
               or (itemDescs($ds; $r) as $i | ($i | length) > 0 and secretL($i; $r; $d + 1))
               or ([ $ds[] | .additionalProperties | objects | descs(.; $r; 0) ] | add // [] | . as $a | ($a | length) > 0 and secretL($a; $r; $d + 1)));
def secretDeepL($ds; $r; $d):
  $d < 8 and (secretL($ds; $r; 0)
              or any($ds[] | .properties | objects | keys[]; . as $k | childDescs($ds; $k; $r) as $c | secretDeepL($c; $r; $d + 1))
              or (itemDescs($ds; $r) as $i | ($i | length) > 0 and secretDeepL($i; $r; $d + 1))
              or ([ $ds[] | .additionalProperties | objects | descs(.; $r; 0) ] | add // [] | . as $a | ($a | length) > 0 and secretDeepL($a; $r; $d + 1)));
def allowsString($ds):
  any($ds[]; .type == "string" or ((.type | type) == "array" and (.type | index("string") != null))
             or (.type == null and ((has("properties") or has("items") or has("additionalProperties") or has("oneOf") or has("anyOf") or has("allOf") or has("then") or has("else")) | not)));
def maskL($ds; $r):
  if ($ds | length) == 0 then maskText
  elif secretL($ds; $r; 0) then maskAll
  elif type == "object" then with_entries(.key as $k | childDescs($ds; $k; $r) as $c | .value |= maskL($c; $r))
  elif type == "array" then (itemDescs($ds; $r) + (if unread($ds) then [{"x-unresolved": true}] else [] end)) as $i | map(maskL($i; $r))
  elif type == "string" and . != "" and (unread($ds) or (allowsString($ds) | not)) then "\u2022\u2022\u2022\u2022\u2022\u2022"
  else . end;
def descsAt($path; $r): reduce $path[] as $k (descs(.; $r; 0); childDescs(.; $k; $r));
def keepInjected($orig; $gd; $r):
  . as $m | reduce ("compositionApiVersion", "compositionGroup", "compositionId", "compositionInstalledVersion", "compositionKind", "compositionName",
                    "compositionNamespace", "compositionResource", "gracefullyPaused", "krateoNamespace") as $k
    ($m; if ($orig | has($k)) and (["string", "number", "boolean"] | index($orig[$k] | type) != null) and (childDescs($gd; $k; $r) | length) == 0
         then .[$k] = $orig[$k] else . end);
def maskBy($s):
  descs($s; $s; 0) as $rd
  | maskL($rd; $s) as $m
  | if type == "object" and (.global | type) == "object" and ($m | type) == "object" and ($m.global | type) == "object"
    then childDescs($rd; "global"; $s) as $gd | .global as $g | $m | .global |= keepInjected($g; $gd; $s) else $m end;
def maskTop($s):
  descs($s; $s; 0) as $rd
  | with_entries(if (.key == "apiVersion" or .key == "kind" or .key == "metadata") then .
                 else (.key as $k | .value |= maskL(childDescs($rd; $k; $s); $s)) end);
def maskEnv: walk(if type == "object" and (.env | type) == "array"
                  then .env |= map(if type == "object" and (.value | type) == "string" and .value != "" then .value = "\u2022\u2022\u2022\u2022\u2022\u2022" else . end)
                  else . end);
{{- end -}}
