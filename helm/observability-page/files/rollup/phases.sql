SELECT metric, round(sum(dsum)/nullif(sum(dcount),0)*1000, 0) AS mean_ms, sum(dcount) AS samples
FROM (
    SELECT metric, sid, gvr, pgvr, st,
           max(mx_s) - if(any(st) > now() - INTERVAL {iv}, 0, min(mn_s)) AS dsum,
           max(mx_c) - if(any(st) > now() - INTERVAL {iv}, 0, min(mn_c)) AS dcount
    FROM (
        SELECT metric, sid, gvr, pgvr, st, min(min_sum) AS mn_s, max(max_sum) AS mx_s, min(min_count) AS mn_c, max(max_count) AS mx_c
        FROM krateo_portal_hist_1m
        WHERE minute >= toStartOfMinute(now() - INTERVAL {iv}) + INTERVAL 1 MINUTE
        GROUP BY metric, sid, gvr, pgvr, st
        UNION ALL
        SELECT MetricName AS metric,
               ResourceAttributes['service.instance.id'] AS sid,
               ResourceAttributes['krateo.io/composition-gvr'] AS gvr,
               Attributes['krateo.composition.gvr'] AS pgvr,
               StartTimeUnix AS st, min(Sum) AS mn_s, max(Sum) AS mx_s, min(Count) AS mn_c, max(Count) AS mx_c
        FROM otel_metrics_histogram
        WHERE MetricName IN ('unstructured_runtime.reconcile.queue.wait.duration_seconds','unstructured_runtime.reconcile.get.duration_seconds','composition_rbac_generation_duration_seconds','composition_rbac_apply_duration_seconds')
          AND TimeUnix > now() - INTERVAL {iv}
          AND TimeUnix < toStartOfMinute(now() - INTERVAL {iv}) + INTERVAL 1 MINUTE
        GROUP BY metric, sid, gvr, pgvr, st
    )
    GROUP BY metric, sid, gvr, pgvr, st
)
GROUP BY metric
FORMAT JSON
