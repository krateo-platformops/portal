SELECT toDateTime(toStartOfInterval(TimeUnix, INTERVAL {step:UInt32} SECOND)) AS ts,
       sumIf(Value, Attributes['krateo.sli.error'] = 'true') / sum(Value) AS failure_share,
       sumIf(Value, Attributes['krateo.sli.error'] = 'true') AS failed,
       sum(Value) AS total
FROM otel_metrics_sum
WHERE MetricName = 'traces.span.metrics.calls'
  AND ServiceName = 'krateo-frontend'
  AND Attributes['span.name'] = 'krateo.widget.fetch'
  AND TimeUnix >= {start:DateTime64(9)} AND TimeUnix < {end:DateTime64(9)}
GROUP BY ts
HAVING sum(Value) > 0
ORDER BY ts
