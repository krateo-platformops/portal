{{/* The resend Form, ONE definition for both places that draw it (the Result of the expired link, and the Result after a request was sent).
     `notice`: the "check your spam folder for a newer link" sentence belongs to the expired-link case only: right after sending there is no newer link, and the
     Result's own text already says what to do. */}}
{{- define "public-pages.resend" -}}
kind: Form
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ .name }}
  namespace: {{ .ctx.Values.namespace }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  widgetData:
    {{/* Shown only when the intake has resend on, so an install that turned it off (POST /resend then answers 404) shows no dead form in the expired-link Result that holds it. Hidden too while loading and when the read fails. */}}
    visibleWhenSource:
      field: resendEnabled
      equals: true
    {{/* The same config read feeds the link lifetime below (B9): shown only when the intake states it, never guessed. */}}
    publicSource:
      path: /request-access/api/v1/config
      fill:
        - forPath: submitCooldown.seconds
          source: resendIntervalSeconds
    {{/* The wait between two sends is the intake's own `resendIntervalSeconds`, read, not copied (a copied default would diverge when an install changes it).
         Absent or failed read: no client wait, and the intake's 429 with Retry-After still applies. */}}
    {{/* No `title`: the form sits inside the expired-link Result, whose title is the page's heading. A title here would take the brand frame's heading (a second h1 in the display face, with the installation line) under it. */}}
    {{- if .notice }}
    notice: "Check your spam folder for a newer link, or ask for a new one here."
    noticeKey: app.public.resend.notice-expired
    noticeVariant: text
    {{- end }}
    {{/* The lifetime is the service's own, as the finished duration in the visitor's language ("15 minutes", "24 hours"). A lifetime that is not a whole number of seconds,
         or absent, leaves the sentence out: never a rounded one. (The released key app.public.resend.lifetime took whole hours, and rounded.) */}}
    footerNotice: "A confirmation link expires after a while."
    footerNoticeKey: app.public.resend.lifetime-duration
    footerNoticeParams:
      duration: "{source:confirmationTtlSeconds|duration}"
    layout: vertical
    size: large
    requiredMark: hidden
    {{/* No cooldown literal here: a copied default would silently diverge when an install changes the intake's `resendIntervalSeconds`. Until the page can read
         GET /request-access/api/v1/config, the wait comes only from the intake's own 429 and its Retry-After (frontend
         submitCooldown honours it). Once it can, `submitCooldown.seconds` is bound to `resendIntervalSeconds`. */}}
    buttonConfig:
      primary:
        label: "Send a new link"
        labelKey: app.public.resend.button
        block: true
        size: large
      secondary:
        hidden: true
    stringSchema: |-
      {
        "type": "object",
        "required": ["email"],
        "properties": {
          "email": { "type": "string", "title": "Email", "titleKey": "app.public.request-access-fields.email-title" }
        }
      }
    validationMessages:
      - { name: email, requiredMessage: "Enter a valid email address, like jane@example.com.", requiredMessageKey: app.public.resend.email-required }
    submitPost:
      path: /request-access/api/v1/resend
      responses:
        - when: { status: [202] }
          result:
            status: info
            icon: fa-envelope
            title: "If a request is pending, we’ve sent a new link"
            titleKey: app.public.resend.sent-title
            subtitle: "Your earlier link still works until you use one of them. Check your inbox, and your spam folder."
            subtitleKey: app.public.resend.sent-text
        - when: { status: [400] }
          fieldErrors:
            names: [email]
            message: "Enter a valid email address, like jane@example.com."
            messageKey: app.public.resend.email-required
        - when: { status: [429] }
          alert:
            type: warning
            title: "Too many requests"
            titleKey: app.public.request-access.rate-limited-title
            description: "A new link was sent recently, or this request has used all its resends. Wait a little, then try again."
            descriptionKey: app.public.resend.rate-limited-text
            retryAfterDescription: "A new link was sent recently, or this request has used all its resends. Try again in {retryAfter}."
            retryAfterDescriptionKey: app.public.request-access.resend-limit
      otherwise:
        alert:
          type: error
          title: "We couldn’t send a new link"
          titleKey: app.public.resend.failed-title
          description: "Something went wrong on our side. Try again later."
          descriptionKey: app.public.resend.failed-text
  resourcesRefs:
    items: []
{{- end -}}
