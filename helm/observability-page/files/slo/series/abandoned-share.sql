SELECT toDateTime(toStartOfInterval(Timestamp, INTERVAL {step:UInt32} SECOND)) AS ts,
       SpanName,
       countIf(SpanAttributes['krateo.interaction.abandoned'] = 'true') / count() AS abandoned
FROM otel_traces
WHERE ServiceName = 'krateo-frontend'
  AND ScopeName = 'snowplow/rum-ingest'
  AND SpanName IN ('krateo.composition.open', 'krateo.form.submit', 'krateo.page.publish')
  AND Timestamp >= {start:DateTime64(9)} AND Timestamp < {end:DateTime64(9)}
GROUP BY ts, SpanName
ORDER BY ts, SpanName
