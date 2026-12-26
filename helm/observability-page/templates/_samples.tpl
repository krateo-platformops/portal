{{/*
  obs.samples: how many samples a p95 needs before it is a verdict. A percentile from a handful of
  samples is the bucket edge of one or two requests, so it gets no verdict and no colour: the cell says
  "Too few samples: N" in neutral gray (app.observability.samples.too-few). THE NUMBER IS HERE, ONCE;
  every p95 of the Observability page reads it through fewSamples. Zero samples is a different case
  ("No samples") and is not few. Availability is not a percentile and does not use this.
  Emits defs only (ends in `;`) on ONE line with no single quote, so it can sit at the head of a
  single-quoted expression or a RESTAction filter.
*/}}
{{- define "obs.samples" -}}
def minSamples: 20; def fewSamples($n): (($n // 0) | tonumber? // 0) as $c | $c > 0 and $c < minSamples;
{{- end }}
