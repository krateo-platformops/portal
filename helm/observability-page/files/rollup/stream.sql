SELECT formatDateTime(Timestamp,'%Y-%m-%dT%H:%i:%SZ') AS ts, ServiceName AS svc, lvl, msg
FROM krateo_portal_log_stream
WHERE TimestampTime > now() - INTERVAL {iv} {svc_cond}
ORDER BY TimestampTime DESC, Timestamp DESC
LIMIT {lim}
FORMAT JSON
