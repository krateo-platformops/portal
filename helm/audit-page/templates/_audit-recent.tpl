{{/* THE INPUT OF audit-recent-by-resource, read in the iterator and in the filter from one definition, so the
     stage that decides whether to call and the output that says what was asked cannot disagree.
       resources: comma-separated resource PLURALS (`rolebindings,clusterroles`). Strict, never stripped: each
                  is a DNS-1035 label (lowercase letters, digits and `-`, starting with a letter, at most 63
                  characters; anchored with \\A and \\z, because `$` also matches before a final newline), there are 1 to 10, none twice. Anything else (a space, a quote, an empty item, an
                  uppercase letter, a `/`, a trailing newline) makes the whole input invalid and the stage makes NO call.
       limit:     an integer clamped to 1..20; absent or not an integer (`abc`, `1.5`) it is 5.
     The checked plurals are the only request text that reaches the SQL, as string literals, @uri-encoded
     where they are spliced (audit.sql.filters' approach for the namespace list); the class admits no quote,
     backslash, space or percent sign. The limit is spliced as the digits of a number the program computed. */}}
{{- define "audit.recent.input" -}}
def okRes: test("\\A[a-z]([-a-z0-9]{0,61}[a-z0-9])?\\z"); def recentIn: ((.resources // "") | tostring | split(",")) as $l | (((.limit // "") | tostring | if test("\\A-?[0-9]{1,6}\\z") then tonumber else 5 end) | if . < 1 then 1 elif . > 20 then 20 else . end) as $n | {res: $l, n: $n, valid: (($l | length) >= 1 and ($l | length) <= 10 and ($l | all(okRes)) and (($l | unique | length) == ($l | length)))};
{{- end }}
