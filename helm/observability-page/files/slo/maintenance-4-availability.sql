WITH
    wins AS (
        SELECT argMax(`start`, synced_at) AS w_start,
               argMax(isNull(`end`), synced_at) AS w_open,
               argMax(ifNull(`end`, `start`), synced_at) AS w_end,
               argMax(settle_seconds, synced_at) AS w_settle
        FROM krateo_maintenance_windows
        GROUP BY uid
        HAVING NOT argMax(deleted, synced_at)
    ),
    eff AS (
        SELECT toDateTime64(least(greatest(w_start, toDateTime64('1970-01-01 00:00:00', 3, 'UTC')), toDateTime64('2200-01-01 00:00:00', 3, 'UTC')), 9) AS f,
               if(w_open, toDateTime64('2200-01-01 00:00:00', 9),
                  toDateTime64(least(greatest(w_end, toDateTime64('1970-01-01 00:00:00', 3, 'UTC')), toDateTime64('2200-01-01 00:00:00', 3, 'UTC')), 9)
                  + toIntervalSecond(least(w_settle, 31536000))) AS t
        FROM wins
    ),
    (SELECT groupArray((f, t)) FROM eff) AS iv
SELECT
    sli_service,
    sumIf(Value, NOT excl)                                                    AS calls,
    sumIf(Value, NOT excl AND Attributes['krateo.sli.error'] = 'true')        AS sli_errors,
    if(calls = 0, NULL, 1 - sli_errors / calls)                               AS availability,
    (toUnixTimestamp64Nano({end:DateTime64(9)}) - toUnixTimestamp64Nano({start:DateTime64(9)})) / 1e9 AS window_seconds,
    (SELECT intervalLengthSum(toUnixTimestamp64Nano(a), toUnixTimestamp64Nano(z)) / 1e9
     FROM (SELECT greatest(f, {start:DateTime64(9)}) AS a, least(t, {end:DateTime64(9)}) AS z FROM eff)
     WHERE z > a)                                                             AS maintenance_seconds
FROM (
    SELECT ServiceName AS sli_service, Value, Attributes, arrayExists(x -> TimeUnix >= x.1 AND TimeUnix < x.2, iv) AS excl
    FROM otel_metrics_sum
    WHERE MetricName = 'traces.span.metrics.calls'
      AND ServiceName IN ('snowplow', 'krateo-frontend')
      AND TimeUnix >= {start:DateTime64(9)} AND TimeUnix < {end:DateTime64(9)}
)
GROUP BY sli_service
ORDER BY sli_service
