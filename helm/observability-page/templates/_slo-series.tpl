{{/* THE SLOs TAB'S TREND CHARTS (X5: the CMP performance SLOs, shown in the portal and not only in HyperDX).

     The 12 tiles of the HyperDX dashboard "CMP performance SLOs", from observability's
     sli-span-metrics.sql, vendored under files/slo/series/ by scripts/vendor-sli-sql.py. Five charts
     under the tab's figures, and the tiles that are not SLIs in a folded "Diagnostics" group.

     THE STEP follows the range chip, so a chart is never more than 48 points: 1 h 2 min (30 points),
     6 h 10 min (36), 24 h 30 min (48), 7 d 4 h (42). The window is the whole slots from the first to
     the one that holds now, [first, now's slot + 1 step): the statement's own `[start, end)`, so the
     slot still filling is a whole one and is drawn "so far". Trends stop at 7 days: the span metrics
     are kept for 7 days, and krateo_slo_daily, which is kept longer, holds one row per day.

     ONE RULE FOR NO DATA. A slot for which a series has no row, or more than one row (the bucket holds
     two histogram layouts: the 2026-11-11 change), or a NULL (a p95 in the overflow bucket, which has no
     upper edge), is {v: null, slot: "missing"}: the chart draws "No data", never a zero. */}}
{{- define "obs-slo-series.window" -}}
(.range // "24h") as $r | ({"1h": [120, 30], "6h": [600, 36], "24h": [1800, 48], "7d": [14400, 42]}[$r] // [1800, 48]) as $sn | $sn[0] as $step | $sn[1] as $n | (now | floor) as $t | ((($t / $step) | floor) * $step) as $cur | "/?default_format=JSON&output_format_json_quote_denormals=1&param_step=" + ($step | tostring) + "&param_start=" + (($cur - ($n - 1) * $step) | strftime("%Y-%m-%d %H:%M:%S")) + "&param_end=" + (($cur + $step) | strftime("%Y-%m-%d %H:%M:%S")) + "&query="
{{- end }}

{{/* The statement, percent-encoded into the path's string literal (as restaction.obs-slo does). */}}
{{- define "obs-slo-series.sql" -}}
{{- .Files.Get (printf "files/slo/series/%s.sql" .id) | urlquery | replace "+" "%20" -}}
{{- end }}

{{/* The jq both RESTActions share: the window as the path read it, and one series laid on its slots. */}}
{{- define "obs-slo-series.jq" -}}
def num: if type == "string" then (tonumber? // null) elif type == "number" then . else null end;
def failed($k): (.[$k] // null) | (. != null and . != [] and . != "");
def commas: tostring | (if test("^[0-9]+$") then (explode | reverse | [recurse(if length > 3 then .[3:] else empty end) | .[0:3]] | map(reverse | implode) | reverse | join(",")) else . end);
def epoch: ((.[0:10] + "T" + .[11:19] + "Z") | fromdateiso8601);
def niceMax($x): if $x <= 0 then 1 else (($x | log10 | floor) as $e | pow(10; $e) as $b | ([1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10] | map(. * $b) | map(select(. >= $x)) | first)) end;
def stepWords: {"1h": "2 minutes", "6h": "10 minutes", "24h": "30 minutes", "7d": "4 hours"};
def spanWords: {"1h": "last hour", "6h": "last 6 hours", "24h": "last 24 hours", "7d": "last 7 days"};
{{- end }}

{{/* One series laid on every slot of the window, and many (one per value of a key). Placed after
     $from, $cur and $step are bound. `v` takes a row and gives its number (or null). */}}
{{- define "obs-slo-series.lines" -}}
| def line($name; $rows; v):
  (reduce $rows[] as $x ({}; .[($x.ts | epoch | tostring)] += [$x])) as $at
  | [ range($from; $cur + 1; $step) as $t
      | ($at[$t | tostring] // []) as $x
      | (if ($x | length) == 1 then ($x[0] | v) else null end) as $val
      | if $val == null then {t: $t, series: $name, v: null, slot: "missing"}
        else {t: $t, series: $name, v: $val} + (if $t == $cur then {slot: "partial"} else {} end) end ];
def lines($rows; key; v): ($rows | map(key) | unique) as $names | [ $names[] as $nm | line($nm; ($rows | map(select(key == $nm))); v) ] | add // [];
def top($rows): [ $rows[] | select(.v != null) | .v ] | max // 0;
def chart($rows; $data; $failed; $target):
  {state: (if $failed then "error" elif ($rows | length) == 0 then "noSamples" else "ok" end),
   data: (if $failed or ($rows | length) == 0 then [] else $data end),
   max: niceMax(([top($data), $target] | max) * 1.15)};
{{- end }}

{{/* The charts: one Card, one LineChart and one Alert (the chart's empty or failed state) each. `ra` is
     the RESTAction the chart reads, `key` its place in `.charts`, `target` the objective drawn as a
     dashed reference line (a G2 lineY annotation, in the object form: LineChart turns a bare number in an
     annotation into a Date under xTimeUnit). Colours are palette names. */}}
{{- define "obs-slo-series.charts" -}}
- {key: uiP95, name: ui-p95, ra: obs-slo-series, title: "UI · p95 per interaction · target ≤ 2 s", height: 200, target: 2000, targetLabel: "target 2 s", yTitle: ms, colors: {Page load: cyan, Open a composition: magenta, Submit a form: violet, Publish a page: olive}, legend: true, note: "Each point is the upper edge of the bucket that holds p95: the real value is between it and the edge below. A bucket above 10 s has no upper edge and is left out.", empty: "krateo-frontend sent no spans. It sends none while its OTEL_COLLECTOR_URL is empty, which is the default; if that is set, nobody used the portal in this window."}
- {key: apiP95, name: api-p95, ra: obs-slo-series, title: "API · p95 · target ≤ 500 ms", height: 160, target: 500, targetLabel: "target 500 ms", yTitle: ms, colors: {"snowplow, every route": cyan}, legend: false, note: "The upper edge of the bucket that holds p95, over every snowplow request.", empty: "The collector stored no snowplow span metrics in this window."}
- {key: apiFail, name: api-fail, ra: obs-slo-series, title: "API · failure share · objective ≤ 0.1 %", height: 160, target: 0.1, targetLabel: "objective 0.1 %", yTitle: "%", colors: {snowplow: magenta}, legend: false, note: "5xx or no response, over every snowplow request. 4xx is not a failure.", empty: "The collector stored no snowplow span metrics in this window."}
- {key: wfFail, name: wf-fail, ra: obs-slo-series, title: "UI · widget fetch failure share", height: 160, yTitle: "%", colors: {widget fetch: violet}, legend: false, note: "5xx or no response; 4xx is not a failure.", empty: "krateo-frontend sent no widget fetches in this window."}
- {key: wf4xx, name: wf-4xx, ra: obs-slo-series, title: "UI · widget fetch 4xx (not failures)", height: 160, yTitle: calls, legend: true, note: "Calls per point, one line per status code.", empty: "No widget fetch answered 4xx in this window, or krateo-frontend sent none."}
- {key: spans, name: spans, ra: obs-slo-diagnostics, diag: true, title: "SLI spans counted, by span name", height: 160, yTitle: calls, legend: true, note: "The traffic behind every SLI above.", empty: "No SLI span was counted in this window."}
- {key: attrs, name: attrs, ra: obs-slo-diagnostics, diag: true, title: "RUM attributes dropped by snowplow", height: 160, yTitle: attributes, colors: {dropped attributes: olive}, legend: false, note: "The increase of snowplow's cumulative counter, per point.", empty: "snowplow reported no dropped-attribute counter in this window."}
- {key: names, name: names, ra: obs-slo-diagnostics, diag: true, title: "RUM spans dropped for their name", height: 160, yTitle: spans, colors: {dropped for their name: magenta}, legend: false, note: "Anything above 0 is a naming mistake in the frontend.", empty: "snowplow reported no dropped-span counter in this window."}
- {key: abandoned, name: abandoned, ra: obs-slo-diagnostics, diag: true, title: "Abandoned share per action", height: 160, yTitle: "%", legend: true, note: "From SAMPLED traces, so a share of the sampled interactions. A sudden fall with steady traffic means the abandoned flag broke.", empty: "No sampled interaction in this window."}
{{- end }}
