{{/* THE SIGNAL OF ONE ALERT, the bucketed count it is compared with (ALR-3, design caption 3): defs shared by alert-signal's iterator
     (what to ask ClickHouse) and its filter (what to draw). Input: the context with the alert at `.alert`. `signalPlan` says:
       ok      true when the alert counts log lines or spans (no metric, no value read from rows), its interval is 1 minute to
               1 day, and its `where` is empty or only `Column = 'text'` / `Column != 'text'` joined by AND over a few known
               columns with plain text (letters, digits and . _ / : space -). The `where` is a SQL fragment the alert's author wrote; it is
               never put in a query unless it has exactly that shape, so a read-only login can never be asked more than a count;
       reason  why not: "metric" (not a count), "interval" (unreadable or outside 1 minute to 1 day), "where" (not that shape);
       table, column  otel_logs / TimestampTime, or otel_traces / Timestamp for source traces. The logs query bounds `Timestamp`
                      too: the two tables otel_logs can be (partitioned by TimestampTime, or by Timestamp) each find a
                      period best by one of them;
       bucket  the interval in seconds, at least 60: one bucket is one evaluation window, so the threshold line is the same unit;
       q       the query: the buckets of the last 24 hours, `t` the epoch second of a bucket's start, `n` its count.
     No `#` and no single quote, so it opens a jq program in a literal block. */}}
{{- define "alerts.signalDefs" -}}
def signalSecs: (if type == "string" then (capture("^(?<n>[0-9]+)(?<u>[smhd])$")? // null) else null end) | if . == null then null else ((.n | tonumber) * ({ s: 1, m: 60, h: 3600, d: 86400 }[.u])) end;
def signalWhereOk: . == "" or test("^(ServiceName|SeverityText|SpanName|StatusCode) (=|!=) '[A-Za-z0-9._/: -]*'( AND (ServiceName|SeverityText|SpanName|StatusCode) (=|!=) '[A-Za-z0-9._/: -]*')*$");
def signalPlan:
  (.alert.spec // {}) as $sp
  | (($sp.interval // "") | signalSecs) as $secs
  | (($sp.where // "") | tostring) as $where
  | (if ($sp.source // "logs") == "traces" then { table: "otel_traces", column: "Timestamp" } else { table: "otel_logs", column: "TimestampTime", also: " AND Timestamp >= now() - INTERVAL 24 HOUR" } end) as $t
  | (if (($sp.metricRef.name // "") != "") or (($sp.value // "") != "") then "metric"
     elif $secs == null or $secs > 86400 then "interval"
     elif ($where | signalWhereOk | not) then "where"
     else "" end) as $reason
  | (if $secs == null or $secs < 60 then 60 else $secs end) as $b
  | { ok: ($reason == ""), reason: $reason, table: $t.table, column: $t.column, bucket: $b, where: $where,
      q: ("SELECT intDiv(toUnixTimestamp(" + $t.column + "), " + ($b | tostring) + ") * " + ($b | tostring) + " AS t, count() AS n FROM " + $t.table
          + " WHERE " + $t.column + " > now() - INTERVAL 24 HOUR" + ($t.also // "") + (if $where == "" then "" else " AND (" + $where + ")" end)
          + " GROUP BY t ORDER BY t FORMAT JSON") };
{{- end -}}
