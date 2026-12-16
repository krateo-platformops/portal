{{/* COPIED FROM helm/blueprints-page/templates/_blueprint-contents.tpl so marketplace-page can include portal.blueprintContentsDefs (a define lives in the chart that declares it). Keep it byte-identical below this header: scripts/test-copied-helpers.py. */}}
{{/*
  portal.blueprintContentsDefs — "What it creates" for a blueprint, from its CompositionDefinition.

  core-provider renders the blueprint's chart at its DEFAULT values when it registers or its chart
  changes, and records the kinds in status.contents (core-provider#599, merged as #605): exactly what
  `helm get manifest` would show, subcharts in, hooks and crds/ out. UX review round 3, approved mockup
  https://claude.ai/artifact/XTHrG6nao9fagYyEf7gL7q. Input: the CompositionDefinition, or null when the
  blueprint is not installed. $cur: the installed chart version. States, none of them an empty list
  that would read as "creates nothing":
    notInstalled  no CompositionDefinition (the marketplace page): known once installed
    none          no status.contents: a core-provider older than the field, or not reconciled yet
    unknown       status.contents.unknown, set INSTEAD of kinds: the chart cannot render at its
                  defaults; helm's offline message (no apiserver text), capped at 1024 bytes
    empty         rendered, and it creates nothing at its defaults: said in words
    known         the kinds; core-provider caps them at 50 and counts the rest in `omitted`, ABSENT
                  when complete; `stale` while the recorded chartVersion is not the installed one,
                  since core-provider keeps the last list during a re-read
  Emits defs only, with no jq `#` comment, so it also works in a folded (`>`) filter.
  Used by blueprints-page (restaction.blueprint-detail) and, as a guarded copy, marketplace-page.
*/}}
{{- define "portal.blueprintContentsDefs" -}}
def contentsPlural($n; $one): ($n | tostring) + " " + $one + (if $n == 1 then "" else "s" end);
def blueprintContents($cur):
  (if . == null then null else (.status.contents // null) end) as $ct
  | if . == null then
      { state: "notInstalled", extra: "not installed", extraKey: "app.shared.blueprint-contents.extra-not-installed", kinds: [], stale: false, foot: "",
        title: "Known once installed.", titleKey: "app.shared.blueprint-contents.not-installed-title",
        body: "What a blueprint creates is read when it is installed on this cluster, at its default values. Install it to see the list here and on its blueprint page.", bodyKey: "app.shared.blueprint-contents.not-installed-body" }
    elif ($ct | type) != "object" then
      { state: "none", extra: "—", kinds: [], stale: false, foot: "",
        title: "Contents not available.", titleKey: "app.shared.blueprint-contents.none-title",
        body: "This cluster's core-provider doesn't record what a blueprint creates yet.", bodyKey: "app.shared.blueprint-contents.none-body" }
    elif ((($ct.unknown // "") | tostring) != "") then
      { state: "unknown", extra: "unknown", extraKey: "app.shared.blueprint-contents.extra-unknown", kinds: [], stale: false, foot: "",
        title: "Not known at default values.", titleKey: "app.shared.blueprint-contents.unknown-title",
        body: ("core-provider: " + ($ct.unknown | tostring)), bodyKey: "app.shared.blueprint-contents.unknown-body", bodyParams: { reason: ($ct.unknown | tostring) },
        hint: "A composition shows what it created on its own page.", hintKey: "app.shared.blueprint-contents.unknown-hint" }
    else
      ([ ($ct.kinds // [])[] | objects
         | { kind: (.kind // ""), group: (.apiVersion // ""), count: (.count // 0),
             countLabel: ("×" + ((.count // 0) | tostring)) } ]) as $kinds
      | (($ct.omitted // 0) | if type == "number" then . else 0 end) as $omitted
      | (($ct.chartVersion // "") | tostring) as $cv
      | ($cur != "" and $cv != "" and $cv != $cur) as $stale
      | (($kinds | length) + $omitted) as $nKinds
      | ([ $kinds[].count ] | add // 0) as $nObjects
      | if $nKinds == 0 then
          { state: "empty", extra: "0 kinds", extraKey: "app.shared.blueprint-contents.extra-kinds", extraParams: { count: 0 }, kinds: [], stale: $stale, foot: "",
            title: "Creates nothing at default values.", titleKey: "app.shared.blueprint-contents.empty-title",
            body: ("Chart " + $cv + " renders no resources until its values ask for some."), bodyKey: "app.shared.blueprint-contents.empty-body", bodyParams: { version: $cv } }
        else
          { state: "known", kinds: $kinds, stale: $stale,
            extra: (if $stale then "from " + $cv else contentsPlural($nKinds; "kind") end),
            extraKey: (if $stale then "app.shared.blueprint-contents.extra-from" else "app.shared.blueprint-contents.extra-kinds" end),
            extraParams: (if $stale then { version: $cv } else { count: $nKinds } end),
            foot: ("At default values · "
                   + (if $stale then "read from chart " + $cv + "; the installed chart is " + $cur + " and is being read"
                      elif $omitted > 0 then "chart " + $cv + " · and " + contentsPlural($omitted; "more kind") + " not listed"
                      else "chart " + $cv + " · " + contentsPlural($nObjects; "resource") + " of " + contentsPlural($nKinds; "kind") end)),
            footKey: (if $stale then "app.shared.blueprint-contents.foot-stale" elif $omitted > 0 then "app.shared.blueprint-contents.foot-omitted" else "app.shared.blueprint-contents.foot-complete" end),
            footParams: (if $stale then { version: $cv, installed: $cur } elif $omitted > 0 then { version: $cv, omitted: $omitted } else { version: $cv, resources: $nObjects, kinds: $nKinds } end) }
        end
    end;
{{- end -}}
