{{/* Helpers for the Token usage tab's spend view (restaction.agents-cost).

     Each jq define is ONE line where it is spliced into a single-line expression, and every value
     taken from .Values is checked here, so nothing unvalidated reaches a path or SQL. */}}

{{/* A string literal of a RESTAction path, encoded once. snowplow passes the program's string
     literals through as written (internal/pathtemplate), so the SQL text must arrive encoded; a
     space is %20, never `+`. */}}
{{- define "agentsCost.enc" -}}
{{- . | urlquery | replace "+" "%20" -}}
{{- end }}

{{/* The namespace of the agent gateway and of its price list. A caller sees spend only when they
     may `get` Gateways here. */}}
{{- define "agentsCost.namespace" -}}
{{- $n := .Values.costs.namespace | default "" -}}
{{- if not (regexMatch "^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$" $n) -}}
{{- fail (printf "costs.namespace %q: must be a namespace name" $n) -}}
{{- end -}}
{{- $n -}}
{{- end }}

{{- define "agentsCost.catalogConfigMap" -}}
{{- $n := .Values.costs.catalogConfigMap | default "" -}}
{{- if not (regexMatch "^[a-z0-9]([-.a-z0-9]{0,251}[a-z0-9])?$" $n) -}}
{{- fail (printf "costs.catalogConfigMap %q: must be a ConfigMap name" $n) -}}
{{- end -}}
{{- $n -}}
{{- end }}

{{- define "agentsCost.catalogKey" -}}
{{- $n := .Values.costs.catalogKey | default "" -}}
{{- if not (regexMatch "^[-._a-zA-Z0-9]{1,253}$" $n) -}}
{{- fail (printf "costs.catalogKey %q: must be a ConfigMap data key" $n) -}}
{{- end -}}
{{- $n -}}
{{- end }}

{{/* Goes into SQL as a quoted string, so no quote or backslash can be in it. */}}
{{- define "agentsCost.comparisonCaller" -}}
{{- $n := .Values.costs.comparisonCaller | default "" -}}
{{- if not (regexMatch "^[A-Za-z0-9._@:+=/-]{1,256}$" $n) -}}
{{- fail (printf "costs.comparisonCaller %q: must be a JWT subject of [A-Za-z0-9._@:+=/-]" $n) -}}
{{- end -}}
{{- $n -}}
{{- end }}

{{/* The window, as absolute epoch seconds, so a preset and a picked range read the same SQL.
     ?range is a preset (1h 6h 12h 24h 3d 7d, default 24h) or `custom`, which the RangePicker writes
     with ?from and ?to (epoch seconds: the start of the first day and the end of the last, in the
     viewer's time zone). The window is clamped to the 7 days the access log and the spans are kept,
     and never ends after now. The chart's bucket follows the span (about 12 to 30 bars). The
     catalog's context tiers become a SQL expression over the call's input tokens `i`: the gateway
     picks a model's tier per call (the highest contextOver below the call's input), so the query
     groups by the highest threshold the call exceeds and the filter applies the tier the gateway
     would; the thresholds are checked to be whole numbers before they reach SQL. Evaluated against
     the resolve dict; binds $range, $custom, $from0, $to0, $from, $to, $span, $bk and $tier. */}}
{{- define "agentsCost.window" -}}
((.range // "24h") | tostring) as $r0 | (now | floor) as $now | ((.from // "") | tostring) as $f0 | ((.to // "") | tostring) as $t0 | ($r0 == "custom" and ($f0 | test("^[0-9]{9,11}$")) and ($t0 | test("^[0-9]{9,11}$"))) as $custom | ({"1h": 3600, "6h": 21600, "12h": 43200, "24h": 86400, "3d": 259200, "7d": 604800}) as $presets | (if $custom then "custom" elif $presets[$r0] != null then $r0 else "24h" end) as $range | (if $custom then ($f0 | tonumber) else $now - $presets[$range] end) as $from0 | (if $custom then ($t0 | tonumber) else $now end) as $to0 | ([$from0, $now - 604800] | max) as $from | ([$to0, $now] | min) as $to | ($to - $from) as $span | (if $span <= 3600 then 300 elif $span <= 21600 then 900 elif $span <= 43200 then 1800 elif $span <= 90000 then 3600 elif $span <= 259200 then 10800 else 21600 end) as $bk | ([ (.catalog // {}) | objects | .[] | objects | (.models // {}) | objects | .[] | objects | (.tiers // []) | arrays | .[] | objects | .contextOver | numbers | select(. > 0 and . < 1000000000 and . == floor) ] | unique | reverse) as $ts | (if ($ts | length) == 0 then "0" else ("multiIf(" + ([ $ts[] | "i > " + tostring + ", " + tostring ] | join(", ")) + ", 0)") end) as $tier
{{- end }}

{{/* The agent gateway's access log: one row per model call it proxied. A retried OTLP export can
     store a row twice, so the rows are reduced to one per call identity first (agentsCost.sql.cid).
     That rule is shared with billing's usage writer and the budget alerts, so all three count the
     same calls: one row per (TraceId, SpanId) when both are non-empty; a row with an empty TraceId
     or SpanId is its own call and is never merged with another row.
     `cost_usd` is what the gateway charged the call when it made it, priced with the list it had
     then, so a later price change does not reprice the past. A call the gateway could not price
     carries none (or 0, when its price list failed to load): `hc` keeps those apart, and the filter
     prices them with today's list.
     `cmp` marks the incident comparison: a call by the comparison caller's own identity that did
     not come from an agent runtime (every agent reaches the model through an OpenAI SDK client;
     the alert provider's comparison is a plain HTTP POST). Split around $bk, $tier and the window. */}}
{{- /* agentgateway 1.6+ (v1.7.0 chosen, observability's heads-up 2026-11-21) moves its OTLP access log
     from scope `request` to `agentgateway.access`. Both shapes are read, so the cost page keeps its numbers
     across the gateway roll and must be live BEFORE it: the scope is IN (both). The client address
     (`src.addr`, then `client.address`) is no longer read: a call is identified by (TraceId, SpanId), not by
     when and from where it came, so two concurrent calls from one NAT'd address stay two. */ -}}
{{- /* The call identity of an access-log row, one ClickHouse expression: `<TraceId>/<SpanId>` when both are
     non-empty, else a per-row key that no other row has. The caller then keeps one row per `cid`
     (ORDER BY ts LIMIT 1 BY cid). The id-less key is rowNumberInAllBlocks(): a counter shared by every
     thread of the query, so no two rows get the same value (identical id-less rows stay two), and it is
     computed once per row where the projection runs, which is inside the subquery that is then
     de-duplicated (the totals query; the pairing reads only rows that have both ids).
     It is not stable between runs, and need not be: it is only ever compared within one query. The
     `row/` prefix cannot collide with a hex id. A random UUID was not used: nothing in ClickHouse's
     contract says it is evaluated once per row in every position (a CTE or a join side may be
     re-evaluated). */ -}}
{{- /* THE COMPARISON CALLER'S CONDITION, written once and used by both queries (the totals and the pairing with the agents), so one call is flagged the same way in both: the alert provider's own call that no agent runtime made (an OpenAI client user agent is an agent's). */ -}}
{{- define "agentsCost.sql.cmp" -}}
(LogAttributes['jwt.sub'] = '{{ include "agentsCost.comparisonCaller" . }}' AND NOT match(LogAttributes['user_agent'], '^(Async)?OpenAI/'))
{{- end }}
{{- define "agentsCost.sql.cid" -}}
if(TraceId != '' AND SpanId != '', concat(TraceId, '/', SpanId), concat('row/', toString(rowNumberInAllBlocks())))
{{- end }}
{{- define "agentsCost.sql.gw1" }}SELECT toUnixTimestamp(toStartOfInterval(ts, INTERVAL {{ end }}
{{- define "agentsCost.sql.gw2" }} SECOND)) AS t, usr, team, principal, model, provider, cmp, {{ end }}
{{- define "agentsCost.sql.gw3" }} AS tier, cost > 0 AS hc, count() AS calls, sum(i) AS inp, sum(c) AS cached, sum(o) AS outp, sum(r) AS reas, sum(cost) AS rec FROM (SELECT Timestamp AS ts, {{ include "agentsCost.sql.cid" . }} AS cid, LogAttributes['jwt.sub'] AS usr, LogAttributes['team'] AS team, LogAttributes['principal'] AS principal, if(LogAttributes['model'] != '', LogAttributes['model'], LogAttributes['gen_ai.request.model']) AS model, LogAttributes['gen_ai.provider.name'] AS provider, {{ include "agentsCost.sql.cmp" . }} AS cmp, toUInt64OrZero(LogAttributes['gen_ai.usage.input_tokens']) AS i, toUInt64OrZero(LogAttributes['gen_ai.usage.cache_read.input_tokens']) AS c, toUInt64OrZero(LogAttributes['gen_ai.usage.output_tokens']) AS o, toUInt64OrZero(LogAttributes['gen_ai.usage.reasoning_tokens']) AS r, toFloat64OrZero(LogAttributes['cost_usd']) AS cost FROM otel_logs WHERE ScopeName IN ('request', 'agentgateway.access') AND has(mapKeys(LogAttributes), 'gen_ai.usage.input_tokens') AND Timestamp >= toDateTime({{ end }}
{{- define "agentsCost.sql.until" }}) AND Timestamp < toDateTime({{ end }}
{{- /* The same window on TimestampTime: otel_logs is partitioned by it or by Timestamp, depending on who created it. TimestampTime is Timestamp cut to the second and both bounds are whole seconds, so these take no row away and add none. */}}
{{- define "agentsCost.sql.ttSince" }}) AND TimestampTime >= toDateTime({{ end }}
{{- define "agentsCost.sql.ttUntil" }}) AND TimestampTime < toDateTime({{ end }}
{{- define "agentsCost.sql.gw4" }}) ORDER BY ts LIMIT 1 BY cid) GROUP BY t, usr, team, principal, model, provider, cmp, tier, hc ORDER BY t LIMIT 20000 FORMAT JSON{{ end }}

{{/* Spend per agent. The gateway cannot tell agents apart (they share a ModelConfig and send the
     caller's token), and the agent runtime's own span per model call cannot be priced on its own:
     it reports no cached tokens (0 on every kagent span), while the gateway sees most agent input
     served from cache. So each gateway row is attributed to the agent through the trace, never by
     guessing: the access row's (TraceId, SpanId) is the gateway's own span in otel_traces; its
     ParentSpanId is the agent's HTTP client span; that span's ParentSpanId is the kagent LLM span
     (`kagent.app_name` = <namespace>__NS__<name>, `-` written `_`, with the call's tokens). All
     three hops are inside one TraceId and each is one to one, so a call is one row and one span.
     The agent is read from the LLM span, not from the HTTP span's ServiceName: `kagent.app_name`
     carries the namespace, which is what the readable-agent list and the agent's link are keyed by,
     and the service name does not. A row whose chain does not resolve (no TraceId or SpanId, a
     gateway span with no parent as the older agent build sent no traceparent, a hop missing) is
     attributed to no agent: it stays in every total and shows under "Other calls". Nothing is
     matched on model, tokens or time. The matched rows carry the gateway's own tokens, provider
     and recorded cost, and are priced like every other gateway row.

     A call is timed at its END: the gateway logs it when it completes; a span is stamped when it
     starts, so its end is Timestamp + Duration. A matched call counts in the window its gateway row
     is in, the rule every other figure follows, so the agents never add up to more than the Spend
     figure. The join looks a minute past both edges, so a call that straddles one is still found.
     `spans` counts the matched spans that end inside the window and the second part counts every
     such span, so a call with no gateway row is counted and said, not guessed. Spans (every hop)
     are read from 15 minutes before the window, longer than the gateway lets a model call run
     (10 minutes). Only the agents the caller can read are asked for. The inner joins leave no
     NULL to read (join_use_nulls does not matter). Split around the window, the agent list and $tier. */}}
{{- define "agentsCost.sql.agA" }}WITH toDateTime({{ end }}
{{- define "agentsCost.sql.agB" }}) AS wf, toDateTime({{ end }}
{{- define "agentsCost.sql.agC" }}) AS wt, [{{ end }}
{{- define "agentsCost.sql.agD" }}] AS apps, acc AS (SELECT Timestamp AS ts, TraceId AS tid, SpanId AS gsid, if(LogAttributes['model'] != '', LogAttributes['model'], LogAttributes['gen_ai.request.model']) AS model, LogAttributes['gen_ai.provider.name'] AS provider, {{ include "agentsCost.sql.cmp" . }} AS cmp, toUInt64OrZero(LogAttributes['gen_ai.usage.input_tokens']) AS i, toUInt64OrZero(LogAttributes['gen_ai.usage.cache_read.input_tokens']) AS c, toUInt64OrZero(LogAttributes['gen_ai.usage.output_tokens']) AS o, toUInt64OrZero(LogAttributes['gen_ai.usage.reasoning_tokens']) AS r, toFloat64OrZero(LogAttributes['cost_usd']) AS cost FROM otel_logs WHERE ScopeName IN ('request', 'agentgateway.access') AND has(mapKeys(LogAttributes), 'gen_ai.usage.input_tokens') AND TraceId != '' AND SpanId != '' AND Timestamp >= wf - INTERVAL 1 MINUTE AND Timestamp < wt + INTERVAL 1 MINUTE AND TimestampTime >= wf - INTERVAL 1 MINUTE AND TimestampTime < wt + INTERVAL 1 MINUTE ORDER BY ts LIMIT 1 BY tid, gsid) SELECT 'm' AS k, app, model, provider, {{ end }}
{{- define "agentsCost.sql.agE" }} AS tier, cost > 0 AS hc, countIf(gin) AS calls, sumIf(i, gin) AS inp, sumIf(c, gin) AS cached, sumIf(o, gin) AS outp, sumIf(r, gin) AS reas, sumIf(cost, gin) AS rec, uniqExactIf(sid, sin) AS spans, cmp FROM (SELECT l.app AS app, g.model AS model, g.provider AS provider, g.i AS i, g.c AS c, g.o AS o, g.r AS r, g.cost AS cost, g.cmp AS cmp, (g.ts >= wf AND g.ts < wt) AS gin, (l.te >= wf AND l.te < wt) AS sin, l.lsid AS sid FROM acc AS g INNER JOIN (SELECT TraceId AS tid, SpanId AS gsid, ParentSpanId AS hsid FROM otel_traces WHERE ParentSpanId != '' AND (TraceId, SpanId) IN (SELECT tid, gsid FROM acc) AND Timestamp >= wf - INTERVAL 15 MINUTE AND Timestamp < wt + INTERVAL 1 MINUTE LIMIT 1 BY tid, gsid) AS w ON g.tid = w.tid AND g.gsid = w.gsid INNER JOIN (SELECT TraceId AS tid, SpanId AS hsid, ParentSpanId AS lsid FROM otel_traces WHERE ParentSpanId != '' AND (TraceId, SpanId) IN (SELECT TraceId, ParentSpanId FROM otel_traces WHERE (TraceId, SpanId) IN (SELECT tid, gsid FROM acc) AND Timestamp >= wf - INTERVAL 15 MINUTE AND Timestamp < wt + INTERVAL 1 MINUTE) AND Timestamp >= wf - INTERVAL 15 MINUTE AND Timestamp < wt + INTERVAL 1 MINUTE LIMIT 1 BY tid, hsid) AS h ON w.tid = h.tid AND w.hsid = h.hsid INNER JOIN (SELECT TraceId AS tid, SpanId AS lsid, addNanoseconds(Timestamp, Duration) AS te, SpanAttributes['kagent.app_name'] AS app FROM otel_traces WHERE has(mapKeys(SpanAttributes), 'kagent.app_name') AND has(mapKeys(SpanAttributes), 'gen_ai.usage.input_tokens') AND has(apps, SpanAttributes['kagent.app_name']) AND Timestamp >= wf - INTERVAL 15 MINUTE AND Timestamp < wt + INTERVAL 1 MINUTE LIMIT 1 BY tid, lsid) AS l ON h.tid = l.tid AND h.lsid = l.lsid) GROUP BY app, model, provider, tier, hc, cmp UNION ALL SELECT 's' AS k, app, '' AS model, '' AS provider, 0 AS tier, false AS hc, uniqExact(sid) AS calls, 0 AS inp, 0 AS cached, 0 AS outp, 0 AS reas, 0 AS rec, 0 AS spans, 0 AS cmp FROM (SELECT SpanId AS sid, SpanAttributes['kagent.app_name'] AS app, addNanoseconds(Timestamp, Duration) AS te FROM otel_traces WHERE has(mapKeys(SpanAttributes), 'kagent.app_name') AND has(mapKeys(SpanAttributes), 'gen_ai.usage.input_tokens') AND has(apps, SpanAttributes['kagent.app_name']) AND Timestamp >= wf - INTERVAL 15 MINUTE AND Timestamp < wt AND te >= wf AND te < wt) GROUP BY app FORMAT JSON{{ end }}

{{/* Number handling, pricing and display, for the filter.

     PRICING, for a call the gateway did not price when it made it, IS THE GATEWAY'S OWN
     (agentgateway crates/agentgateway/src/llm/catalog): a model is
     looked up under the provider that served it, then under any provider of the catalog; the
     tier is the one with the highest contextOver the call's input exceeds; cached input is split
     out of input and billed at cacheRead when the model has that rate; reasoning is part of
     output and billed at the reasoning rate, else the output rate. Rates are USD per 1M tokens,
     written as strings. A model with no entry, or an entry with no rate, is unpriced: counted,
     never priced at 0. */}}
{{- define "agentsCost.defs" -}}
def num: if type == "number" then . elif type == "string" then (tonumber? // 0) else 0 end;
def rate: if type == "number" then . elif type == "string" then (tonumber? // null) else null end;
{{ include "portal.readFailureDefs" . }}
def errText($e): $e | errCause;
# The cause of a failed read as a WORD the catalogue picks its phrase by (a select), never as text:
# "none" when nothing failed, one of denied, timeout, unreachable, notfound, and "other" for the rest.
def errKind($e): if ($e | errCause) == "" then "none" else ($e | readCauseKind | if . == "failed" then "other" else . end) end;
# The English fallback phrase for a known cause; an unknown cause leaves the bracket out.
def causeWord($k): if $k == "denied" then " (access was denied)" elif $k == "timeout" then " (the read timed out)" elif $k == "unreachable" then " (the source could not be reached)" elif $k == "notfound" then " (it was not found)" else "" end;
def commas: tostring | if length <= 3 then . else ((.[0:(length % 3)]) as $h | ([$h] + [range(length % 3; length; 3) as $i | .[$i:$i+3]]) | map(select(. != "")) | join(",")) end;
def fixedAbs($d): pow(10; $d) as $m | ((. * $m) | round) as $n | (($n / $m) | floor) as $w | (($n - $w * $m) | round | tostring) as $f | ($w | commas) + (if $d == 0 then "" else "." + (if ($d - ($f | length)) > 0 then ("0000000000"[0:($d - ($f | length))]) else "" end) + $f end);
def fixed($d): if . < 0 then (-. | fixedAbs($d)) as $p | (if ($p | test("^[0.,]*$")) then $p else "-" + $p end) else fixedAbs($d) end;
def usd: if . == null then "—" elif . <= 0 then "$0.00" elif . < 0.001 then "< $0.001" elif . < 0.1 then "$" + fixed(3) else "$" + fixed(2) end;
def compact: if . >= 1000000000 then (. / 1000000000 | fixed(1)) + "B" elif . >= 1000000 then (. / 1000000 | fixed(1)) + "M" elif . >= 1000 then (. / 1000 | fixed(1)) + "k" else (round | tostring) end;
def plain($d): fixed($d) | gsub(","; "");
def usdCell($d): if . == null then "—" elif . > 0 then plain($d) else (0 | plain($d)) end;
{{- /* The same decimals for the whole column: 2, unless some row is a positive sum under a cent, which would otherwise be written 0.00 (then 4 for every row). */}}
def spendDec($rows): if ([ $rows[] | .usd | select(. != null and . > 0 and . < 0.01) ] | length) > 0 then 4 else 2 end;
{{- /* A tile's amount as a catalog message with the number as its argument, so the viewer's language writes it (1,56 $); the English text stays beside it. */}}
def usdKey: if . <= 0 then {valueKey: "app.agents.cost.bar-usd", valueParams: {value: 0}} elif . < 0.001 then {valueKey: "app.agents.cost.bar-usd-tiny"} elif . < 0.1 then {valueKey: "app.agents.cost.bar-usd-small", valueParams: {value: .}} else {valueKey: "app.agents.cost.bar-usd", valueParams: {value: .}} end;
{{- /* A token count as a number and the unit it is written in (k, M, B or none): the catalog message writes the number in the viewer's language and the unit word. */}}
def scaled: if . >= 1000000000 then {v: (. / 1000000000), u: "b"} elif . >= 1000000 then {v: (. / 1000000), u: "m"} elif . >= 1000 then {v: (. / 1000), u: "k"} else {v: round, u: "n"} end;
def kTokens: . / 1000 | plain(1);
def shareCell($of): if $of <= 0 or . == null then "—" else (. * 100 / $of) | plain(1) end;
def entryFor($cat; $prov; $model): [ ([$prov] + ($cat | keys))[] | select(. != "") as $p | (($cat[$p] // {}).models // {})[$model] | objects ] | first;
def ratesFor($e; $tier): ($e.rates // {}) as $base | ([ ($e.tiers // [])[] | objects | select(((.contextOver | num) > 0) and ((.contextOver | num) <= $tier)) ] | sort_by(.contextOver | num) | last) as $t | if $t == null then $base else $base + ($t.rates // {}) end;
def price($r; $u): ($r.input | rate) as $ri | ($r.cacheRead | rate) as $rc | ($r.output | rate) as $ro | ($r.reasoning | rate) as $rr | (if $rc != null then [([$u.i - $u.c, 0] | max), $u.c] else [$u.i, 0] end) as $in | ([$u.o - $u.r, 0] | max) as $out | ($in[0] * ($ri // 0) + $in[1] * ($rc // 0) + $out * ($ro // 0) + $u.r * ($rr // $ro // 0)) / 1000000;
def costOf($cat; $prov; $x): entryFor($cat; $prov; $x.model) as $e | if $e == null then null else (ratesFor($e; $x.tier) as $r | if ($r | length) == 0 then null else price($r; $x) end) end;
def sums: { calls: (map(.calls) | add // 0), i: (map(.i) | add // 0), c: (map(.c) | add // 0), o: (map(.o) | add // 0), usd: (map(.usd // 0) | add // 0), unpriced: (map(select(.usd == null) | .calls) | add // 0) };
{{- end }}
