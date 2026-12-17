{{/* THE RULE IN WORDS, one definition for the alert page's Details card ("Fires when") and the /alerts list's "Fires when" column
     (ALR-3): the two never say different things about one alert. `firesWhenOf` takes an Alert object and gives the sentence
     ("the number of matching log lines over 5 minutes is at least 1"), "" when it has no name. `intervalwords` and `num` ride
     along (the detail page also says how often it is checked). Included in a literal `|` filter block. */}}
{{- define "alerts.firesWhenDefs" -}}
# An interval ("1h", "15m", "1d", "30s") in words: { span: "1 hour" | "15 minutes", every:
# "every hour" | "every 15 minutes" }. One it cannot read is said as written.
def intervalwords:
  (if type == "string" then (capture("^(?<n>[0-9]+)(?<u>[smhd])$")? // null) else null end) as $m
  | if $m == null then { span: tostring, every: ("every " + tostring) }
    else ($m.n | tonumber) as $k | ({ s: "second", m: "minute", h: "hour", d: "day" }[$m.u]) as $unit
    | { span: ($m.n + " " + $unit + (if $k == 1 then "" else "s" end)),
        every: (if $k == 1 then "every " + $unit else "every " + $m.n + " " + $unit + "s" end) } end;
def num: if . == null then "?" else tostring end;
def firesWhenOf:
  (.spec // {}) as $sp
  | (($sp.where // "") | tostring) as $where
  | (($sp.interval // "") | tostring) as $interval
  | ($interval | if . == "" then null else intervalwords end) as $iw
  | (if (.metadata.name // "") == "" then ""
     else
       (if ($sp.source // "logs") == "traces" then "spans" else "log lines" end) as $rows
       | ({ avg: "average", max: "maximum", min: "minimum", sum: "sum", p95: "95th percentile", increase: "increase" }[$sp.aggregation // ""]
          // ($sp.aggregation // "value")) as $agg
       | (if ($sp.metricRef.name // "") != "" then
            "the " + $agg + " of " + $sp.metricRef.name
            + (if ($sp.ratio // null) != null then " as a share" else "" end)
            + (if (($sp.groupBy // []) | length) > 0 then " per " + ($sp.groupBy | join(", ")) else "" end)
          elif ($sp.value // "") != "" then "the " + $agg + " of a value read from matching " + $rows
          elif $where == "" then "the number of " + $rows
          else "the number of matching " + $rows end) as $subject
       | ($sp.threshold | num) as $t
       | ($sp.thresholdType // "above") as $tt
       | ({ above: "at least ", above_exclusive: "more than ", below: "less than ", below_or_equal: "at most ",
            equal: "exactly ", not_equal: "anything but " }[$tt]) as $op
       | (if $tt == "between" then "between " + $t + " and " + ($sp.thresholdMax | num)
          elif $tt == "not_between" then "outside " + $t + " to " + ($sp.thresholdMax | num)
          elif $op != null then $op + $t
          else $tt + " " + $t end) as $cmp
       | (($sp.consecutiveWindows // 1) | if . > 1 then ", " + tostring + " intervals in a row" else "" end) as $windows
       | $subject + (if $iw == null then "" else " over " + $iw.span end) + " is " + $cmp + $windows
     end);
  
# The same rule as the parameters of the catalog message app.alerts.detail.fires-when (the page's language), beside the English
# sentence above: the words are the catalog's, the numbers and names are the alert's. `valueKey` + `valueParams` for a Descriptions item.
def firesWhenKeyed:
  (.spec // {}) as $sp
  | (($sp.where // "") | tostring) as $where
  | (($sp.interval // "") | tostring) as $interval
  | (if $interval == "" then null else ($interval | capture("^(?<n>[0-9]+)(?<u>[smhd])$")? // null) end) as $m
  | ($sp.aggregation // "value") as $aggRaw
  | ($sp.thresholdType // "above") as $tt
  | { valueKey: "app.alerts.detail.fires-when",
      valueParams: {
        subject: (if ($sp.metricRef.name // "") != "" then "metric" elif ($sp.value // "") != "" then "value" elif $where == "" then "count" else "match" end),
        rows: (if ($sp.source // "logs") == "traces" then "spans" else "logs" end),
        agg: (if (["avg", "max", "min", "sum", "p95", "increase", "value"] | index($aggRaw)) != null then $aggRaw else "other" end),
        agg_raw: ($aggRaw | tostring),
        metric: ($sp.metricRef.name // ""),
        share: (if ($sp.ratio // null) != null then "yes" else "no" end),
        per: (if (($sp.groupBy // []) | length) > 0 then ($sp.groupBy | join(", ")) else "none" end),
        span_unit: (if $interval == "" then "none" elif $m == null then "raw" else $m.u end),
        span_n: (if $m == null then 0 else ($m.n | tonumber) end),
        span_raw: $interval,
        cmp: (if (["above", "above_exclusive", "below", "below_or_equal", "equal", "not_equal", "between", "not_between"] | index($tt)) != null then $tt else "other" end),
        cmp_raw: ($tt | tostring),
        t: ($sp.threshold | num),
        tmax: ($sp.thresholdMax | num),
        windows: (($sp.consecutiveWindows // 1) | if . > 1 then . else 1 end) } };
# "every 5 minutes" as parameters of app.alerts.detail.every.
def everyKeyed:
  (if type == "string" then (capture("^(?<n>[0-9]+)(?<u>[smhd])$")? // null) else null end) as $m
  | { valueKey: "app.alerts.detail.every",
      valueParams: (if $m == null then { unit: "raw", n: 0, raw: tostring } else { unit: $m.u, n: ($m.n | tonumber), raw: "" } end) };

{{- end -}}
