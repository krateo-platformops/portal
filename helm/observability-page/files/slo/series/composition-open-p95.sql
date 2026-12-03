WITH
    agg AS (
        SELECT toDateTime(toStartOfInterval(TimeUnix, INTERVAL {step:UInt32} SECOND)) AS ts,
               ExplicitBounds AS b, sumForEach(BucketCounts) AS bc
        FROM otel_metrics_histogram
        WHERE MetricName = 'traces.span.metrics.duration'
          AND ServiceName = 'krateo-frontend'
          AND Attributes['span.name'] = 'krateo.composition.open'
          AND TimeUnix >= {start:DateTime64(9)} AND TimeUnix < {end:DateTime64(9)}
        GROUP BY ts, ExplicitBounds
    )
SELECT ts, p95_ms, p95_lower_ms, samples
FROM (
    SELECT ts, b, arraySum(bc) AS n,
           arrayFirstIndex(x -> x >= 0.95 * n, arrayCumSum(bc)) AS i95,
           if(i95 > length(b), NULL, b[i95]) AS p95_ms,
           if(i95 <= 1, 0, b[i95 - 1]) AS p95_lower_ms,
           n AS samples
    FROM agg
    WHERE n > 0
)
ORDER BY ts
