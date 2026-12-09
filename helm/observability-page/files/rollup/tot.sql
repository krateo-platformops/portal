SELECT sum(n) AS total, uniqExact((service, msg)) AS distinct_problems
FROM (
    SELECT service, msg, sum(occurrences) AS n
    FROM krateo_portal_error_1m
    WHERE minute >= toStartOfMinute(now() - INTERVAL {iv}) + INTERVAL 1 MINUTE
    GROUP BY service, msg
    UNION ALL
    SELECT service, msg, count() AS n
    FROM (
        SELECT ServiceName AS service, msg160 AS msg
        FROM krateo_portal_log_stream
        WHERE lvl = 'ERROR'
          AND TimestampTime > now() - INTERVAL {iv}
          AND TimestampTime < toStartOfMinute(now() - INTERVAL {iv}) + INTERVAL 1 MINUTE
    )
    GROUP BY service, msg
)
FORMAT JSON
