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
| The Platform's default | ConfigMap `<release namespace>/portal-language` (shipped empty) | `data["defaultLocale"]`: `en` or `it` | Settings > Platform > Language, and nothing else | every signed-in person |

**The person's choice reuses the dashboard's grant.** Whatever provisions a person creates their ConfigMap with
a Role that lets them `get`, `update` and `patch` exactly that name (see
[dashboard-personalization](./dashboard-personalization.md)). A Role names an object, not a key, so `locale`
sits beside `layout.json` under the same grant and nothing is widened. The provisioning never writes `data`
(it would be overwritten at the next sign-in), so it never touches `locale`, and the dashboard's Reset removes
only `layout.json`.

**The Platform's default is shipped empty.** The portal chart ships ConfigMap `portal-language` with no `data`,
and the Settings form only patches `data.defaultLocale` (no create). Empty or absent means English. Why a roll
cannot revert the admin's value: the composition controller merges three ways (the last release's manifest, this
one's, the live object) and only touches keys a manifest names. The manifest names no `data` key, so `data.defaultLocale`
is the live object's alone and survives every upgrade. The chart never sets a `data` key (`scripts/test-user-locale.py`
and `test-settings-platform.py` fail if it does) and the object is `helm.sh/resource-policy: keep`. The settings-page
chart grants the editor groups `get`, `update`, `patch` on `portal-language` alone (no create). The portal chart grants every
signed-in person (`system:authenticated`) `get` on `portal-language` alone.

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

## Translating a sidebar entry: `krateo.io/nav-label-key`

A page root names its sidebar entry with the annotation `krateo.io/nav-label`, an English string. Beside it, put
`krateo.io/nav-label-key`, the frontend catalog key of that name:

```yaml
metadata:
  annotations:
    "krateo.io/nav-label": "Platform review"
    "krateo.io/nav-label-key": "app.reviews.header.title"
```

The `sidebar-nav` RESTAction emits the key as the item's `labelKey`, beside `label` (the Menu CRD declares
`items[].labelKey` since frontend-crds 1.8.133). The frontend shows the catalog text in the person's language and
falls back to `label`, so the English literal stays. The key is read only where there is a `nav-label`: a root with no
label is a hidden route, and a key alone would resolve into a label and give it a sidebar entry.

- Use the page's own header-title key when the sidebar text and the header text are the same (`app.<area>.header.title`),
  else add a key `app.<area>.nav.label` to the frontend catalog (`ui/src/i18n/en.json` and `it.json`).
- `scripts/lint-nav-label-key.py` refuses a `nav-label` with no key, a key with no label, a key that is not
  `app.<area>.<component>.<purpose>`, a key missing from the frontend catalog (English or Italian), and a catalog text that
  is not the `nav-label`. It reads the catalog from the frontend's main, so the catalog change merges first.
- The heading, `krateo.io/nav-group`, is translated the same way with `krateo.io/nav-group-key`
  (`app.portal.nav-group.<name>`: operations, administration, observability, platform, builders). The RESTAction emits it
  as the item's `groupKey` beside `group` (the Menu CRD declares `items[].groupKey` since frontend-crds 1.8.199), only
  where the root has a `nav-group`. The same lint pairs group and key and holds the catalog text equal to the group name.
- Charts of another repository adopt it the same way: the annotation beside their `krateo.io/nav-label`. Nothing else in
  this chart changes for them, and an install that has the annotation but a frontend without the key shows the label.
