# App download launch — web offer + messages to users

Owner request 2026-12-16: everyone who opens the public pages sees a download offer for the
store apps (Android live 2026-12-11, iOS live 2026-12-15), and a message goes to all users.

## Owner decisions (2026-12-16)

| # | Decision |
|---|---|
| D1 | Offer shape = a **TOP bar** on every public page (owner: "why a bottom bar? it should be an upper bar"). |
| D2 | Phones AND computers. Phone = one button for its own store; computer = both badges + QR. |
| D3 | Web chat: the old «ثبّت ريحان» (add-to-home-screen) card becomes store buttons; `/about_us/app` gets store buttons on top, browser steps below. |
| D4 | Message goes out BOTH as «رسائل ريحان» (web only — must not pop up inside the apps) AND by email. |
| D5 | Owner line added to both messages: «حرصنا على أن تجربة ريحان في التطبيق ما تقل جودتها عن تجربة الموقع». |

## Store links

- Google Play: https://play.google.com/store/apps/details?id=com.rayhanai.app
- App Store: https://apps.apple.com/sa/app/id6835106802
- Smart link (new): https://rayhanai.com/download → iPhone → App Store, Android → Google Play, else → /about_us/app

## Build (branch `feat/app-download`, worktree `C:\Programming\LUNA_AI_app_download`)

1. Frontend: top bar (`AppDownloadBar` in `SitePageShell`), `/download` route, chat card swap,
   `/about_us/app` store buttons, `MobileApplication` JSON-LD + Organization `sameAs`,
   `app_store_click` analytics event. Official Arabic badges + QR in `public/brand/stores/`.
2. Backend + DB: migration 251 `announcements.surfaces` (`{web,app}` default) + surface filter
   by `X-App-Platform` (app requests never see `{web}` messages).
3. Email: `scripts/email/broadcast.py` + `templates/app_launch/` — dry run by default,
   `--expect-count` guard, throttle, resumable sent-log. Sender = receipts SMTP (noreply@).

## Drafts — FOR OWNER REVIEW (words only; layout is the owner's to change)

### «رسائل ريحان» (audience `all`, surfaces `{web}`)

Title: ريحان صار تطبيقاً على جوالك

```
ريحان الآن متاح كتطبيق على آيفون وأندرويد.

حرصنا على أن تجربة ريحان في التطبيق ما تقل جودتها عن تجربة الموقع.

ادخل بحسابك نفسه، وتلقى محادثاتك وملفاتك وباقتك مثل ما هي.
وفعّل التنبيهات عشان يوصلك إشعار أول ما يجهز بحثك، بدون ما تنتظر والصفحة مفتوحة.

[حمّل من App Store](https://apps.apple.com/sa/app/id6835106802)
[حمّل من Google Play](https://play.google.com/store/apps/details?id=com.rayhanai.app)
```

### Email (all confirmed emails, minus internal/test/reviewer accounts)

Subject: تطبيق ريحان متاح الآن على آيفون وأندرويد

```
مرحباً،

يسعدنا نبلغك إن ريحان صار تطبيقاً على جوالك، ومتاح الآن على App Store وGoogle Play.

حرصنا على أن تجربة ريحان في التطبيق ما تقل جودتها عن تجربة الموقع.

ادخل بحسابك نفسه، وتلقى محادثاتك وملفاتك وباقتك مثل ما هي.
وفعّل التنبيهات عشان يوصلك إشعار أول ما يجهز بحثك.

[App Store]   [Google Play]

فريق ريحان
rayhanai.com
```
Footer: وصلتك هذه الرسالة لأن لديك حساباً في ريحان. إذا ما تبغى رسائل مثل هذي، رد على هذه الرسالة بكلمة «إيقاف».

## Rollout order (each step needs the owner's go)

1. Owner approves the code → push `feat/app-download` to master (quiet window: a master push
   restarts the backend and kills in-flight searches).
2. Apply migration 251 BEFORE the backend deploy finishes (it is backward-compatible).
3. Verify live: bar on public pages, `/download` redirects, badges/QR load, app requests don't
   see web-only messages.
4. Owner approves the message words → INSERT the «رسائل ريحان» row (surfaces `{web}`).
5. Email: `--test-to` one address → owner checks it in Gmail → `--send --expect-count N` to the
   exact count the owner says yes to.
