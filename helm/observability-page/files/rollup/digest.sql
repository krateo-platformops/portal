SELECT service, msg, sum(n) AS occurrences,
       formatDateTime(max(last), '%Y-%m-%dT%H:%i:%SZ') AS last_ts
FROM (
    SELECT service, msg, sum(occurrences) AS n, max(last_ts) AS last
    FROM krateo_portal_error_1m
    WHERE minute >= toStartOfMinute(now() - INTERVAL {iv}) + INTERVAL 1 MINUTE
    GROUP BY service, msg
    UNION ALL
    SELECT service, msg, count() AS n, max(ts) AS last
    FROM (
        SELECT ServiceName AS service, msg160 AS msg, Timestamp AS ts
        FROM krateo_portal_log_stream
        WHERE lvl = 'ERROR'
          AND TimestampTime > now() - INTERVAL {iv}
          AND TimestampTime < toStartOfMinute(now() - INTERVAL {iv}) + INTERVAL 1 MINUTE
    )
    GROUP BY service, msg
)
GROUP BY service, msg
ORDER BY occurrences DESC, service, msg
LIMIT 40
FORMAT JSON
