---
type: Usage
title: portal — language
description: How the portal chooses a language (the person's own, else the Platform's default, else English), where each is stored and who may read and write it, and what a cluster must provide for the switcher to be enabled.
resource: oci://ghcr.io/krateo-platformops/charts/portal
tags: [portal, i18n, language, restactions, rbac, settings]
timestamp: 2026-11-30T00:00:00Z
---

# Language

The portal speaks English and Italiano. Which one a person sees is decided once, at sign-in, before the first
paint, in this order: **the person's own choice, else the Platform's default, else English**. The sign-in page
stays English.

## Two places

| | Where | Key | Written by | Read by |
|---|---|---|---|---|
| The person's choice | ConfigMap `<layout.namespace>/dashboard-<h>` (the one the dashboard keeps its layout in) | `data["locale"]`: `en` or `it` | the person, from the account menu, as themselves through snowplow `/call` (a merge PATCH) | the person |
| The Platform's default | ConfigMap `<release namespace>/portal-language` | `data["defaultLocale"]`: `en` or `it` | Settings > Platform > Language, and nothing else | every signed-in person |

**The person's choice reuses the dashboard's grant.** Whatever provisions a person creates their ConfigMap with
a Role that lets them `get`, `update` and `patch` exactly that name (see
[dashboard-personalization](./dashboard-personalization.md)). A Role names an object, not a key, so `locale`
sits beside `layout.json` under the same grant and nothing is widened. The provisioning never writes `data`
(it would be overwritten at the next sign-in), so it never touches `locale`, and the dashboard's Reset removes
only `layout.json`.

**The Platform's default has no chart.** No chart ships `portal-language`; the Settings form creates it on the
first save and patches it after. An absent object means English. The settings-page chart grants the editor
groups `create` on configmaps in the release namespace (a name cannot narrow a create, so it is namespace-wide:
the group can create a ConfigMap that does not exist yet and nothing else) and `get`, `update`, `patch` on
`portal-language` alone. The portal chart grants every signed-in person (`system:authenticated`) `get` on
`portal-language` alone.

## Reading it: `user-locale`

The shell reads one RESTAction, `user-locale`, before it paints, dialled as the caller (no `endpointRef`, no
`userAccessFilter`: the apiserver's RBAC is the authorization). It carries the caller's username in the request
as a lookup key only. It answers:

```json
{ "state": "ready", "available": true, "cmName": "dashboard-<h>", "namespace": "krateo-user-layouts",
  "personal": "it", "orgDefault": "en" }
```

`personal` and `orgDefault` are `en`, `it` or `""` (nothing set, or a value there is no catalog for). The order
above is applied by the frontend, in one place.

`state` is the dashboard's, word for word, because the step that decides it is the same step:

| The apiserver says to the person's own read | `state` | The switcher |
|---|---|---|
| 200 | `ready` | enabled |
| 403 or 404 | `disabled` | disabled, "Personal settings aren't enabled on this platform"; the person gets the Platform's default |
| anything else | `unreadable` | disabled; the person gets the Platform's default |
| no username | `anonymous` | not read |

`scripts/test-user-locale.py` compares the two steps and the two tables from the rendered charts and runs both
programs on the same cases, so "the switcher is disabled" and "Customize is disabled" cannot disagree.

If the whole read fails, the person sees the Platform's default when it is known, else English, and the
error is logged.

## What a cluster provides

The same as for the dashboard: where nothing provisions the per-person ConfigMap and its Role (no Kyverno, no
namespace, no ConfigMap, no grant) the switcher is shown disabled and everyone sees the Platform's default.
