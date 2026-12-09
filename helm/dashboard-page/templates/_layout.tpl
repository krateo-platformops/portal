{{/*
  The personalizable parts of /dashboard, and the one way every widget of this chart reads and writes
  a person's layout. SEE restaction.dashboard-layout.yaml for the storage and the reasons.

  dashboard.sections: the sections a person can hide, move and fold, in their DEFAULT order (the order
  of today's dashboard). `id` is what the saved layout names; the chart fixes the ids, a saved id this
  list does not hold is ignored, and a section new to this list takes its default place. `open` and
  `collapsed` are the two widgets a placed section can be (the same widget, starting open or folded:
  a widget cannot know a viewer's layout and the data it shows at once, so the choice is the page
  root's). `always` marks a section that is there whatever the data (the others hide themselves when
  they have nothing to show: no Namespace picked, no source in view), so it is the one a "hidden"
  count may name.
*/}}
{{- define "dashboard.sections" -}}
[
  {"id": "guide",    "label": "Get started",           "open": "dashboard-section-guide",    "collapsed": "dashboard-section-guide-collapsed",    "always": false},
  {"id": "welcome",  "label": "Welcome cards",         "open": "dashboard-section-welcome",  "collapsed": "dashboard-section-welcome-collapsed",  "always": false},
  {"id": "stats",    "label": "Stat cards",            "open": "dashboard-section-stats",    "collapsed": "dashboard-section-stats-collapsed",    "always": true},
  {"id": "health",   "label": "Health of compositions", "open": "dashboard-section-health",   "collapsed": "dashboard-section-health-collapsed",   "always": true},
  {"id": "tenants",  "label": "Tenants",               "open": "dashboard-section-tenants",  "collapsed": "dashboard-section-tenants-collapsed",  "always": false},
  {"id": "capacity", "label": "Capacity in use",       "open": "dashboard-section-capacity", "collapsed": "dashboard-section-capacity-collapsed", "always": false},
  {"id": "needs",    "label": "Needs you",             "open": "dashboard-needs-you",        "collapsed": "dashboard-needs-you-collapsed",        "always": true},
  {"id": "recent",   "label": "Recent changes",        "open": "dashboard-recent-changes",   "collapsed": "dashboard-recent-changes-collapsed",   "always": true}
]
{{- end -}}

{{/*
  dashboard.layoutStage: the step that reads the caller's own layout ConfigMap, in a RESTAction's `api`.

  THE PATH IS BUILT FROM THE CALLER'S USERNAME, which snowplow injects (a widget declaring
  `identityContext: [username]` gets the JWT's, and a client-sent one is stripped), so the RESTAction
  sees `.username` and its cache is per person. The username is only a lookup key: the step is dialled
  AS THE CALLER (no endpointRef, no userAccessFilter), so the apiserver's RBAC is the authorization,
  and a person with no Role on their ConfigMap gets 403 whatever name they ask for.

  THE GATE. Without a username (snowplow's prewarm resolves with no identity) the path would be the
  half-built `.../configmaps/dashboard-`, so the step must not RUN: a `dependsOn.iterator` that
  yields no element runs no request (scripts/lint-ra-paths.py). The iterator is where the absent
  username becomes an empty array; the path only reads what the element guarantees.

  `sha256` is a snowplow jq builtin (snowplow#1664), hence the chart's `krateo.io/requires-snowplow`.
*/}}
{{- define "dashboard.layoutStage" -}}
- name: layoutCm
  dependsOn:
    name: ""
    iterator: '[ select((.username // "") != "") | { username: .username } ]'
  path: '${ "/api/v1/namespaces/{{ .Values.layout.namespace }}/configmaps/dashboard-\(.username | sha256 | .[0:16])" }'
  verb: GET
  continueOnError: true
  errorKey: layoutError
{{- end -}}

{{/*
  dashboard.layoutDefs: the jq every widget that WRITES the layout shares, as defs (no single quote and no
  `#`, so it can open an expression written in single quotes).

    layoutDoc($sections; $pinned; $scope)   the layout.json text: the document of the header comment of
                                            restaction.dashboard-layout.yaml, `order` being the place in
                                            the array.
    move($sections; $id; $d)                the sections with $id swapped with its visible neighbour, $d
                                            being -1 (up) or 1 (down); the sections when it has none.

  `$sections` is dashboard-layout's `sections` (every section, in order, hidden ones included): a move is
  among the VISIBLE ones, so Move up on the first one shown does not slip past a hidden one for nothing.
  The input of a Button is that RESTAction's whole answer.
*/}}
{{- define "dashboard.layoutDefs" -}}
def layoutDoc($sections; $pinned; $scope): { version: 1, sections: [ $sections | to_entries[] | { id: .value.id, visible: .value.visible, order: .key, collapsed: .value.collapsed } ], pinned: $pinned, scope: { namespaces: $scope } } | tojson;
def move($sections; $id; $d): ($sections | map(.id) | index($id)) as $i | ([ range(0; ($sections | length)) | select($sections[.].visible) ]) as $vis | ($vis | index($i)) as $k | (if $k == null then null else $vis[$k + $d] end) as $j | if $j == null then $sections else $sections | .[$i] as $x | .[$j] as $y | .[$i] = $y | .[$j] = $x end;
{{- end -}}

{{/*
  dashboard.layoutRef: the ONE resourcesRefsTemplate of a widget that writes the layout: a PATCH of the
  caller's own ConfigMap, named by dashboard-layout's `cmName`. PATCH, not PUT: a merge patch of
  `data["layout.json"]` needs no resourceVersion and touches nothing else of the object (last write wins,
  which is all a layout needs), and the Role provisioned for the person grants get, update and patch on
  that name only. Not offered while there is no name (no identity), so a Button never points nowhere.
*/}}
{{- define "dashboard.layoutRef" -}}
resourcesRefsTemplate:
- iterator: '${ [ select((.cmName // "") != "") ] }'
  template:
    id: layout-cm
    apiVersion: v1
    resource: configmaps
    namespace: {{ .Values.layout.namespace }}
    name: ${ .cmName }
    verb: PATCH
{{- end -}}

{{/*
  dashboard.compositionStages: the two steps that list the compositions the caller may see, the SAME definitions
  helm/portal's compositions-list uses (portal.crdsStage and portal.allCompositionsStage, _composition-stages.tpl,
  copied into this chart and kept byte-identical by scripts/test-copied-helpers.py), so a field added to the
  projection is in both and snowplow's stage cache serves one read to all of them.
*/}}
{{- define "dashboard.compositionStages" -}}
{{ include "portal.crdsStage" . }}
{{ include "portal.allCompositionsStage" . }}
{{- end -}}
