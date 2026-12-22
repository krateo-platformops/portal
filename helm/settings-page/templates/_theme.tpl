{{/*
  The Theme form's fields, by section, as the ONE list the form's widgets are generated from.

  `name` is the Form field's name AND the Theme's own path (`token.colorPrimary`): the form is
  composable, so a field's name is flat, and ThemePreview reads the form's live values under these same
  names. `slug` makes the widget names (settings-theme-<slug>). `kind` is the control: colour (ColorPicker),
  text (Input), number (InputNumber), mode (Radio). `wide` takes the whole row.
*/}}
{{- define "settings.theme.sections" -}}
- id: appearance
  title: Appearance
  fields:
    - { name: mode, slug: mode, label: Mode, kind: mode }
    - { name: token.fontSize, slug: font-size, label: "Font size (px)", kind: number }
    - { name: token.fontFamily, slug: font-family, label: Font family, kind: text, wide: true }
- id: colours
  title: Colours
  fields:
    - { name: token.colorPrimary, slug: colour-primary, label: Primary colour, kind: colour }
    - { name: token.colorBgContainer, slug: colour-card, label: Card background, kind: colour, lg: 6 }
    - { name: token.colorBgLayout, slug: colour-page, label: Page background, kind: colour, lg: 6 }
    - { name: token.colorBorder, slug: colour-border, label: Border, kind: colour }
    - { name: token.colorText, slug: colour-text, label: Text, kind: colour }
- id: sidebar
  title: Sidebar
  fields:
    - { name: custom.sidebar.bgGradientStart, slug: sidebar-start, label: Gradient start, kind: colour }
    - { name: custom.sidebar.bgGradientEnd, slug: sidebar-end, label: Gradient end, kind: colour }
- id: menu
  title: Menu
  fields:
    - { name: custom.menu.itemColor, slug: menu-item, label: Item text, kind: colour }
    - { name: custom.menu.itemHoverColor, slug: menu-hover, label: Item text on hover, kind: colour }
    - { name: custom.menu.itemSelectedBg, slug: menu-selected-bg, label: Selected item background, kind: colour }
    - { name: custom.menu.itemSelectedColor, slug: menu-selected, label: Selected item text, kind: colour }
- id: logo
  title: Logo
  fields:
    - { name: logo.url, slug: logo-url, label: Logo address, kind: text, wide: true }
    - { name: logo.alt, slug: logo-alt, label: Logo description, kind: text, wide: true }
{{- end -}}

{{/* The Theme's field names, as a JSON array: the one list both save expressions are built from. */}}
{{- define "settings.theme.keys" -}}
{{- $keys := list -}}
{{- range (include "settings.theme.sections" . | fromYamlArray) }}{{ range .fields }}{{ $keys = append $keys .name }}{{ end }}{{ end -}}
{{ $keys | toJson }}
{{- end -}}

{{/*
  The save expressions: the form's flat values (`.json`) as the Theme's own nested widgetData.

  An empty field is an unset one (null). A group whose fields are all unset is itself null, so no
  empty `custom.sidebar: {}` is left behind to suppress the Theme widget's rail fallback.

  UPDATE (a merge-patch) sends the nulls: a key is removed by setting it null, so a field the person
  emptied stops applying. CREATE sends none: there is nothing to remove, and a null in a create body
  is not something to rely on, so it is walked out.
*/}}
{{- define "settings.theme.widgetDataJq" -}}
def v: if . == null or . == "" then null else . end; def collapse: if type == "object" then (map_values(collapse) | if length > 0 and all(.[]; . == null) then null else . end) else . end; .json as $f | {{ include "settings.theme.keys" . }} as $keys | reduce $keys[] as $k ({}; setpath($k | split("."); ($f[$k] | v))) | map_values(collapse)
{{- end -}}

{{- define "settings.theme.createJq" -}}
${ {{ include "settings.theme.widgetDataJq" . }} | walk(if type == "object" then with_entries(select(.value != null)) else . end) }
{{- end -}}

{{- define "settings.theme.updateJq" -}}
${ {{ include "settings.theme.widgetDataJq" . }} }
{{- end -}}
