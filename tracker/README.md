# RedPhoto Studio tracker

The owner's admin page and logger for every copy of RedPhoto Studio: https://redphoto-tracker.edenkjames1307.workers.dev/
(passcode in `Downloads\Temp\RedPhoto tracker passcode.txt`). A Cloudflare Worker with a D1 database on the owner's own
Cloudflare account, never Red Dot's.

What it shows, per copy (each reports every minute, `desktop/tracker.cjs` in the app):

- online or offline, version, whether a newer one is out, the update's progress
- the studio's day: customers, orders, paid, edited, printed, sent, errors
- the system check (cameras, printer, agent, studio look, Gemini, email, WhatsApp, disk, backup, stuck work)
- the computers signed in, the work in the queue
- Activity: every staff action with the bill number and who did it (customer names, phones and emails never leave the studio)
- Errors: every error line from the studio's log, and the studio server stopping
- Logs it sent: the full logs, when you press Send logs

Buttons: Update now, Restart, Send logs, Activity; More has automatic updates on or off, Look for an update now, a name
for the copy, and Take off this list. Update all appears when there is more than one copy.

## Chat with each studio (its agent and its staff)

Press Chat on a copy's card (a red number shows unread messages, and the page's tab title counts them all). One thread
per studio, the same one its staff see on the Support screen in the app:

- **To their agent**: the studio's agent (Claude on the studio's own computer, on the studio's Claude plan) answers from
  a fresh picture of the studio: version and update state, the day, the work in the queue, the system check, stuck work,
  error lines, recent activity, the end of the log, any bill number named in the question. It cannot run or change
  anything. Its answer comes back in a minute or two (the app carries messages every few seconds while the chat is open).
- **To staff**: shows on the Support screen with a sound and a red number; the agent does not answer.
- The staff can ask their agent or write to you from the Support screen; you see all of it.
- **Problem found**: when something goes wrong (a new error line, stuck work, a failed check or update) the studio's
  agent writes what happened, the likely cause and what to do, at most once an hour; the card shows it in red.
- Your messages show waiting for the app, delivered, then seen. "as Red Dot" under the box sets the name the studio sees.

Phone numbers, email addresses and keys are blanked from the studio's messages on the way. Kept a year.

## Updates need one read only GitHub key (once)

Installers are releases of the private repo EJ1307/redphoto-studio. The Worker reads them with a key kept as a Cloudflare
secret; the app never holds a GitHub key. Until the key is there, the page says "the Worker has no GITHUB_TOKEN secret"
and Update now answers with that reason.

1. github.com, Settings, Developer settings, Personal access tokens, Fine-grained tokens, Generate new token.
   Name: RedPhoto tracker. Expiration: No expiration (or a year). Repository access: Only select repositories,
   EJ1307/redphoto-studio. Permissions: Contents, Read-only. Generate, copy it.
2. In this folder:

   ```
   npx wrangler secret put GITHUB_TOKEN
   ```

   and paste the key. On the page, press Check GitHub: it shows the newest version.

## Releasing a new version

1. Raise `version` in `desktop/package.json`, build (`desktop/CLAUDE-INSTALL.md`, Build), test.
2. `gh release create v2.3.1 "desktop/dist/RedPhoto Studio Setup 2.3.1.exe" --repo EJ1307/redphoto-studio --title "RedPhoto Studio 2.3.1" --notes "..."`
   (with `GH_TOKEN="$(gh auth token --user EJ1307)"` in front when the active gh account is another one).
3. Every copy with automatic updates on downloads it within the hour and puts it in when the app next opens, at a quiet
   moment in the evening, or when someone presses Restart to update. To push it at once: Update now on the page.

## Running it

- Deploy: `npx wrangler deploy` here (signed in with `wrangler login` as the owner).
- Local test: `npx wrangler dev --local --port 8790` with `.dev.vars` (TRACKER_PASS_SHA256 of `local-test-pass`,
  GITHUB_TOKEN=fake-token-for-tests, GITHUB_API pointing at a stand in for GitHub).
- New passcode without a code change: `npx wrangler secret put TRACKER_PASS_SHA256` with the SHA-256 of the new one.
- Data kept: activity 60 days, errors 30 days, the last 6 log uploads per copy, commands 90 days, chat a year.
