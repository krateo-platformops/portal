WITH
    wins AS (
        SELECT argMax(`start`, synced_at) AS w_start,
               argMax(isNull(`end`), synced_at) AS w_open,
               argMax(ifNull(`end`, `start`), synced_at) AS w_end,
               argMax(settle_seconds, synced_at) AS w_settle,
               max(synced_at) AS w_synced
        FROM krateo_maintenance_windows
        GROUP BY uid
        HAVING NOT argMax(deleted, synced_at)
    ),
    eff AS (
        SELECT toDateTime64(least(greatest(w_start, toDateTime64('1970-01-01 00:00:00', 3, 'UTC')), toDateTime64('2200-01-01 00:00:00', 3, 'UTC')), 9) AS f,
               if(w_open, toDateTime64('2200-01-01 00:00:00', 9),
                  toDateTime64(least(greatest(w_end, toDateTime64('1970-01-01 00:00:00', 3, 'UTC')), toDateTime64('2200-01-01 00:00:00', 3, 'UTC')), 9)
                  + toIntervalSecond(least(w_settle, 31536000))) AS t,
               w_synced AS s
        FROM wins
    ),
    day_ca AS (
        SELECT day, max(computed_at) AS ca
        FROM krateo_slo_daily FINAL
        WHERE day >= toDate({start:DateTime64(9)}, 'UTC') AND day < toDate({end:DateTime64(9)}, 'UTC')
        GROUP BY day
    ),
    pieces AS (
        SELECT greatest(e.f, toDateTime64(c.day, 9, 'UTC'), {start:DateTime64(9)}) AS a,
               least(e.t, toDateTime64(c.day + 1, 9, 'UTC'), {end:DateTime64(9)}) AS z,
               toDateTime64(c.ca, 3, 'UTC') >= e.s AS applied
        FROM eff AS e CROSS JOIN day_ca AS c
    )
SELECT
    d.service                                                     AS sli_service,
    sumIf(d.calls, NOT d.in_maintenance)                          AS calls,
    sumIf(d.calls, d.sli_error AND NOT d.in_maintenance)          AS sli_errors,
    if(calls = 0, NULL, 1 - sli_errors / calls)                   AS availability,
    if(calls = 0, NULL, (1 - 0.999) * calls)                      AS error_budget_calls,
    if(calls = 0, NULL, 1 - sli_errors / ((1 - 0.999) * calls))   AS budget_remaining,
    min(d.day)                                                    AS first_day,
    max(d.day)                                                    AS last_day,
    uniqExact(d.day)                                              AS days_with_data,
    (toUnixTimestamp64Nano({end:DateTime64(9)}) - toUnixTimestamp64Nano({start:DateTime64(9)})) / 1e9 AS window_seconds,
    (SELECT intervalLengthSum(toUnixTimestamp64Nano(a), toUnixTimestamp64Nano(z)) / 1e9
     FROM (SELECT greatest(f, {start:DateTime64(9)}) AS a, least(t, {end:DateTime64(9)}) AS z FROM eff)
     WHERE z > a)                                                 AS maintenance_seconds,
    (SELECT intervalLengthSum(toUnixTimestamp64Nano(a), toUnixTimestamp64Nano(z)) / 1e9 FROM pieces WHERE z > a)
      - (SELECT intervalLengthSum(toUnixTimestamp64Nano(a), toUnixTimestamp64Nano(z)) / 1e9 FROM pieces WHERE z > a AND applied)
                                                                  AS maintenance_not_applied_seconds
FROM krateo_slo_daily AS d FINAL
WHERE empty(d.bounds)
  AND d.service IN ('snowplow', 'krateo-frontend')
  AND d.day >= toDate({start:DateTime64(9)}, 'UTC') AND d.day < toDate({end:DateTime64(9)}, 'UTC')
GROUP BY d.service
ORDER BY d.service
