{{/*
  portal.schemaDefaultsDefs — a blueprint's form defaults against its chart's values (core-provider
  2.13.137, portal#576). Approved mockup: https://claude.ai/artifact/WmME7NoHKtz4LE78EVPk35.
  Exception-only: nothing unless status.schemaDefaults is present, which core-provider omits when the
  two agree, when another definition owns the chart, and on a version older than 2.13.137. Absent
  therefore renders nothing; it is never read from the condition's message.

  Input: the CompositionDefinition's status.schemaDefaults (or null) and the action sentence.
    { differ: [{ path, schema?, values?, kind }]  (sorted by path, at most 10), dropped }
  `schema` and `values` are real JSON values of any type; they are shown as JSON text (a string in
  quotes, an object compact), never by string concatenation of the value itself.
    kind valueDiffers                 "path: form <schema> · chart <values>"
    kind schemaDefaultWithoutValuesKey "path: form default <schema> · no chart value"
    kind valuesValueInvalid           "path: chart value <values> isn't valid for the form"

  schemaDefaultsNotice($sd; $action; $actionKey) -> null, or
    { title, titleKey, action, actionKey, total, rowItems: [{text, textKey?, textParams?}], rowsFold: {label, labelKey, labelParams} | null }
  total is differ.length + dropped; above 3 the rows are folded under "Show the <total> fields"
  (rowsFold), 3 or fewer carry no rowsFold and are drawn open. "+N more" is the last row, from `dropped`, only when it is above 0. The action
  sentence is the caller's: blueprint-detail takes it from the generated reason table
  (_reason-actions.tpl), never from a string here.

  Emits defs only, with no jq `#` comment.
*/}}
{{- define "portal.schemaDefaultsDefs" -}}
def sdItem: (.path // "") as $p | (.kind // "") as $k
  | if $k == "valueDiffers" then { text: ($p + ": form " + (.schema | tojson) + " · chart " + (.values | tojson)), textKey: "app.blueprints.detail.defaults-row-differs", textParams: { field: $p, form: (.schema | tojson), chart: (.values | tojson) } }
    elif $k == "schemaDefaultWithoutValuesKey" then { text: ($p + ": form default " + (.schema | tojson) + " · no chart value"), textKey: "app.blueprints.detail.defaults-row-no-chart-value", textParams: { field: $p, form: (.schema | tojson) } }
    elif $k == "valuesValueInvalid" then { text: ($p + ": chart value " + (.values | tojson) + " isn't valid for the form"), textKey: "app.blueprints.detail.defaults-row-invalid", textParams: { field: $p, chart: (.values | tojson) } }
    else { text: $p } end;
def schemaDefaultsNotice($sd; $action; $actionKey):
  if ($sd | type) != "object" then null
  else
    (($sd.differ // []) | map(select(type == "object"))) as $differ
    | (($sd.dropped // 0) | if type == "number" and . > 0 then floor else 0 end) as $dropped
    | (($differ | length) + $dropped) as $total
    | if $total == 0 then null
      else {
        title: "Form defaults differ from the chart's values",
        titleKey: "app.blueprints.detail.defaults-differ-title",
        action: $action,
        actionKey: $actionKey,
        total: $total,
        rowItems: ([ $differ[] | sdItem ] + (if $dropped > 0 then [ { text: ("+" + ($dropped | tostring) + " more"), textKey: "app.blueprints.detail.defaults-row-more", textParams: { n: $dropped } } ] else [] end)),
        rowsFold: (if $total > 3 then { label: ("Show the " + ($total | tostring) + " fields"), labelKey: "app.blueprints.detail.defaults-differ-fold", labelParams: { count: $total } } else null end)
      } end
  end;
{{- end -}}
