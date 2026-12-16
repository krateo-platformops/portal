{{/* COPIED FROM helm/portal/templates/_guide-steps.tpl so this chart can include portal.guideStepsDefs (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  portal.guideStepsDefs: the default four-step guide of a person's first composition (P3), as jq, computed once.

  guideSteps($rolls): $rolls is the rollout (portal.compositionRollout) of each composition the caller can see, NEWEST FIRST, each
  as { name, ns, ro }, ro being that composition's rollout projection. It reads nothing else and invents nothing: a step is Done only
  when what it says has happened. Output:
    phase    first (no composition yet) | creating | failed | ready
    title, intro   the card's heading and its one paragraph, each with its catalog key
    done     how many of the four steps are done; total is 4
    items    the four steps as the Steps widget draws them: eyebrow (with eyebrowKey and eyebrowParams {n}), title, description, status
             (finish | process | error | wait), each text with its catalog key and the English literal beside it
  The phase is the NEWEST composition's, except that any composition that is Ready makes it `ready`: once one thing works, the guide
  says "You're set up". Step 1 (choose a blueprint) and step 2 (fill in its values) are done as soon as there is a composition,
  since a composition cannot exist without them. Step 3 (Krateo creates it) follows the newest composition: in progress until it is
  Ready, an error when its rollout failed. Step 4 (open it) is the person's own act and can never be checked, so it is the one
  in progress while a composition is Ready, and done only with a published address that opens (never a guess).
  "Usually 1-3 minutes" is a hint on step 3, never a measured time.

  A guide the platform team configures (acmp's cmp-onboarding-guide) replaces these four; that choice is the RESTAction's.
  Defs only, no single quote and no hash, so it can open a jq program in a folded block or a single-quoted YAML string.
*/}}
{{- define "portal.guideStepsDefs" -}}
def guideStep($n; $who; $now; $title; $titleKey; $desc; $descKey; $status): { eyebrow: ("Step " + ($n | tostring) + " · " + (if $who == "you" then "You" else "The platform" end) + (if $now then " · Now" else "" end)),
    eyebrowKey: ({"you": "app.dashboard.guide-default.eyebrow-you", "you-now": "app.dashboard.guide-default.eyebrow-you-now", "platform": "app.dashboard.guide-default.eyebrow-platform", "platform-now": "app.dashboard.guide-default.eyebrow-platform-now"}[$who + (if $now then "-now" else "" end)]), eyebrowParams: {n: $n},
    title: $title, titleKey: $titleKey, description: $desc, descriptionKey: $descKey, status: $status };
def guideSteps($rolls): ($rolls | length) as $owned | ($rolls[0].ro // null) as $newest
  | (any($rolls[]?; .ro.phase == "ready")) as $anyReady
  | (if $owned == 0 then "first" elif $anyReady then "ready" elif ($newest.phase == "failed") then "failed" else "creating" end) as $phase
  | (if $phase == "ready" then "finish" elif $phase == "failed" then "error" elif $owned > 0 then "process" else "wait" end) as $s3
  | (if $phase == "ready" then (if (any($rolls[]?; .ro.address.open == true)) then "finish" else "process" end) else "wait" end) as $s4
  | (if $owned == 0 then "process" else "finish" end) as $s1
  | (if $owned == 0 then "wait" else "finish" end) as $s2
  | [ guideStep(1; "you"; ($s1 == "process"); "Choose a blueprint"; "app.dashboard.guide-default.step1-title"; "Pick a blueprint shared with you."; "app.dashboard.guide-default.step1-desc"; $s1),
      guideStep(2; "you"; ($s2 == "process"); "Fill in its values"; "app.dashboard.guide-default.step2-title"; "A short form. Every field says what it does."; "app.dashboard.guide-default.step2-desc"; $s2),
      guideStep(3; "platform"; ($s3 == "process"); "Krateo creates it"; "app.dashboard.guide-default.step3-title"; "Usually 1–3 minutes. You can watch it here."; "app.dashboard.guide-default.step3-desc"; $s3),
      guideStep(4; "you"; ($s4 == "process"); "Open it"; "app.dashboard.guide-default.step4-title"; "Its address and details appear when it is ready."; "app.dashboard.guide-default.step4-desc"; $s4) ] as $items
  | { phase: $phase, total: 4, done: ([ $items[] | select(.status == "finish") ] | length), items: $items }
    + (if $phase == "first" then { title: "Create your first composition", titleKey: "app.dashboard.guide-default.title-first",
          intro: "A composition is one running service, such as a database or a web app, made from a blueprint your platform team shares with you. It takes four steps and about five minutes.", introKey: "app.dashboard.guide-default.intro-first" }
       elif $phase == "creating" then { title: "Krateo is creating your composition", titleKey: "app.dashboard.guide-default.title-creating",
          intro: "It usually takes 1–3 minutes. You can watch it here.", introKey: "app.dashboard.guide-default.intro-creating" }
       elif $phase == "failed" then { title: "Your composition needs attention", titleKey: "app.dashboard.guide-default.title-failed",
          intro: "The install failed. Krateo keeps trying.", introKey: "app.dashboard.guide-default.intro-failed" }
       else { title: "You’re set up", titleKey: "app.dashboard.guide-default.title-ready",
          intro: "Your first composition is ready. Hide this guide whenever you like.", introKey: "app.dashboard.guide-default.intro-ready" } end);
{{- end -}}
