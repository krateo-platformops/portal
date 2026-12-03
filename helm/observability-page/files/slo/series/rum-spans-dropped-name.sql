SELECT ts, sum(inc) AS dropped_name
FROM (
    SELECT toDateTime(toStartOfInterval(TimeUnix, INTERVAL {step:UInt32} SECOND)) AS ts,
           TimeUnix,
           row_number() OVER w AS rn,
           lagInFrame(Value) OVER w AS prev,
           if(Value >= prev, Value - prev, Value) AS inc
    FROM otel_metrics_sum
    WHERE MetricName = 'snowplow_rum_ingest_spans_total'
      AND Attributes['outcome'] = 'dropped_name'
      AND TimeUnix >= {start:DateTime64(9)} - INTERVAL 5 MINUTE AND TimeUnix < {end:DateTime64(9)}
    WINDOW w AS (PARTITION BY cityHash64(ResourceAttributes, Attributes), StartTimeUnix
                 ORDER BY TimeUnix ROWS BETWEEN 1 PRECEDING AND CURRENT ROW)
)
WHERE rn > 1 AND TimeUnix >= {start:DateTime64(9)}
GROUP BY ts
ORDER BY ts
