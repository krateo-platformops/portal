SELECT toUnixTimestamp(t) AS ts, round(avgIf(vt, m='cpu'), 2) AS cpu_cores, round(avgIf(vt, m='mem')/1073741824, 2) AS mem_gib
FROM (
    SELECT t, s, m, sum(v) AS vt
    FROM (
        SELECT toStartOfInterval(minute, INTERVAL {bk}) AS t, minute AS s, ns, pod, m, sum(sum_v) / sum(n) AS v
        FROM krateo_portal_usage_1m
        WHERE minute >= toStartOfInterval(now() - INTERVAL {iv}, INTERVAL {bk})
        GROUP BY t, s, ns, pod, m
    )
    GROUP BY t, s, m
)
GROUP BY ts
ORDER BY ts
FORMAT JSON
