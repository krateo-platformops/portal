SELECT toDateTime(toStartOfInterval(TimeUnix, INTERVAL {step:UInt32} SECOND)) AS ts,
       Attributes['span.name'] AS span_name,
       sum(Value) AS calls
FROM otel_metrics_sum
WHERE MetricName = 'traces.span.metrics.calls'
  AND ServiceName IN ('snowplow', 'krateo-frontend')
  AND TimeUnix >= {start:DateTime64(9)} AND TimeUnix < {end:DateTime64(9)}
GROUP BY ts, span_name
ORDER BY ts, span_name
