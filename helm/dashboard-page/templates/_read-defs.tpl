{{/*
  dashboard.readDefs: the jq defs a RESTAction of this chart reads its stages with, shared so two of them never word the
  same thing twice (dashboard-inbox, dashboard-tenants). Defs only, one stage-error reader and the quantity text:

    errText($e)      a failed read's class in words ("access was denied", "the source could not be reached"), never its message; "" when the read worked.
    cut($n)          a string cut to $n characters, with an ellipsis.
    shortErr($e)     a failed read's reason, short: the Status' reason in words and its HTTP code, never the raw body.
    rnd($p)          a number rounded to $p-ths.
    coresText        cores to two decimals (three under a tenth).
    bytesUnit        the largest binary unit that reads as 1 or more; bytesIn($u) writes bytes in that unit, to one decimal.

  Needs snowplow's `quantity` module included before it by the includer (its `include "quantity";` is a module directive,
  which comes before every def). Emitted unindented; the includer indents it (nindent).
*/}}
{{- define "dashboard.readDefs" -}}
# snowplow ACCUMULATES an errorKey (resolve.go accumulateErrorKey): a list whose entries are
# the apiserver's Status object or a bare message. "" means the read worked; anything else is the
# failure's CLASS in words (portal.readFailureDefs), never the message, which carries the request.
{{ include "portal.readFailureDefs" . }}
def errText($e): $e | errCause;
def cut($n): if length > $n then (.[0:($n - 1)] + "…") else . end;
# Human units, computed here: cores to two decimals (three under a tenth), bytes in the largest
# binary unit that reads as 1 or more, to one decimal, trailing zeros dropped.
def rnd($p): (. * $p | round) / $p;
def coresText:
  if . == 0 then "0"
  elif . < 0.1 then (rnd(1000) | if . == 0 then "< 0.001" else tostring end)
  else rnd(100) | tostring end;
def bytesUnit: . as $b | first(([["TiB", 1099511627776], ["GiB", 1073741824], ["MiB", 1048576], ["KiB", 1024]][]
                                | select((($b / .[1]) | rnd(10)) >= 1)), ["B", 1]);
def bytesIn($u): ((. / $u[1]) | rnd(10) | tostring) + " " + $u[0];
# A COUNT (pods, PVCs) in the quota's own short form: the largest SI suffix (k, M, G, T, P, E) the number
# is an exact whole of, to one decimal. 1000000000 reads 1G, 10000 reads 10k, 30 stays 30, and 1234 stays
# 1234 because 1.2k would be a different number. The limit picks the unit; the used figure is written in
# that unit when it reaches one (1.5G of 2G) and as the plain count below it (30 of 1G).
def countUnit: . as $n | first(([["E", 1e18], ["P", 1e15], ["T", 1e12], ["G", 1e9], ["M", 1e6], ["k", 1e3]][]
                              | select($n >= .[1] and ((($n / .[1]) | rnd(10)) * .[1]) == $n)), ["", 1]);
def countIn($u): if $u[1] == 1 then tostring else ((. / $u[1]) | rnd(10) | tostring) + $u[0] end;
def countPlainOrIn($u): if . >= $u[1] and ((((. / $u[1]) | rnd(10)) * $u[1]) == .) then countIn($u) else tostring end;
# A failed read's reason, short: the apiserver Status' reason in words and its HTTP code, never
# the raw upstream body (snowplow's envelope for a non-2xx answer carries the body as message).
def shortErr($e):
  [ ($e | if type == "array" then .[] else . end)
    | if type == "object" then
        ([ ((.reason // "") | tostring | select(. != "" and . != "Failure")
            | gsub("(?<a>[a-z])(?<b>[A-Z])"; "\(.a) \(.b)") | ascii_downcase) ] | .[0]) as $why
        | ((.code // null) | if type == "number" then "HTTP " + tostring else null end) as $code
        | if $why != null and $code != null then $why + " (" + $code + ")"
          elif $why != null then $why
          elif $code != null then $code
          else ((.message // "") | tostring | split("\n")[0] | cut(80)) end
      elif . == null then ""
      else (tostring | split("\n")[0] | cut(80)) end ]
  | map(select(. != "")) | unique | join("; ") | cut(120);
{{- end -}}
