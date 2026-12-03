# Email Marketing and Contacts (ncollection_mass_mailing, ncollection_contacts)

Extends Odoo 19 Community's own Email Marketing (`mass_mailing`) and Contacts. Nothing of Odoo's is replaced: the
lists, the composer, the sending queue, the blacklist, the per-list opt-outs and the statistics are Odoo's.

## 1. Campaign recipients (Email Marketing > Mailings > Recipients)

| Piece | Where | Rule |
|---|---|---|
| Mailing Lists | Odoo's field, unchanged | as in Odoo |
| Also include | `mailing.mailing.nc_include_contact_ids` | THIS mailing only; no list membership changes |
| Exclude | `mailing.mailing.nc_exclude_contact_ids` | THIS mailing only; nothing about the person changes |
| Select Existing Contacts | button next to the lists (dialog) | mailing contacts of any list, or people from Contacts |
| Import New Contacts | Odoo's own button (re-labelled) | unchanged |

**The one rule** (`_get_recipients_domain`, the hook Odoo itself uses for the count, the test, the schedule and the
send):

    audience = (contacts of the selected lists  UNION  included contacts)  MINUS  excluded contacts

then Odoo's own sending rules, unchanged: blacklisted, invalid or missing email, one copy per email address
(duplicates across lists), list opt-outs. Two additions to the opt-out list keep consent first:
- an excluded contact's email is opted out of the mailing, so a second contact row with the same email cannot
  bring them back (exclusion wins);
- an included contact who opted out of any list stays opted out (an inclusion never re-subscribes).

**Unsubscribing after an inclusion.** Odoo's unsubscribe link opts the email out of the mailing's lists. A person
the mailing reached only by inclusion is on none of them, so the same step also records a refusal on every mailing
contact with that email (`mailing.contact.nc_marketing_refused`, with its date and a note). From then on no
inclusion sends to that email (checked at send time, so scheduled mailings respect it). No list is joined or left:
the person's own list subscriptions still decide list mailings, as in Odoo. The blacklist stays global, as in Odoo.

**People picked straight from Contacts** are on no list, so no list records their consent: the dialog requires an
explicit confirmation that they agreed to receive marketing email.

**Audience on request.** "Calculate audience" counts (from lists / added / excluded / duplicates / suppressed /
already sent / final, and the A/B sample when the mailing is an A/B test) with the same rule, the same opt-out list
and the mailing's own exclusion-list setting; Preview lists exactly the final contacts. It is never computed on
every form load. The audience of a mailing that is sending or sent cannot change (refused on the server). Selections
are copied with the mailing (so Odoo's A/B winner keeps them). The A/B sample is Odoo's own number: the test share of
the RAW recipient count, picked among contacts no sibling of the campaign mailed yet; a winner skips every contact a
sibling already mailed. Existing and queued mailings (no inclusion or exclusion) resolve exactly as before.

**A refusal is the person's.** `nc_marketing_refused` is written only by the unsubscribe step (as superuser, after
Odoo's token check). A marketing user cannot set, clear or forge it, in the client or over RPC (refused at the ORM).
Clearing one needs a platform technical administrator, on the person's own request.

## 2. Contacts in Email Marketing

- `mailing.contact.partner_id` links a mailing contact to one contact. The contact's data (company, phone, address,
  website, reference, tags, social profiles) is READ through it, live, with the user's own rights
  (`related_sudo=False`): never copied, so it cannot drift. Notes are not exposed (internal, possibly confidential).
- Name and email stay the mailing contact's own: a later change of the contact's email does not silently re-target
  mail (documented choice; re-link to follow it).
- **Import from Contacts** (Mailing List form): pick people (search, filters, select all; people already on the list
  are not offered), and confirm they agreed to receive marketing email (required: joining a list subscribes them). Each person is the existing LINKED mailing contact, else an unlinked one with the same email (now
  linked), else a new one. Only a NEW list membership is created; no subscription, opt-out or blacklist entry is
  changed. Consent is per EMAIL in Odoo, so an email that opted out of the target list on any of its rows, or refused
  marketing, is never added back. A report says: added, new, linked, already on the list, skipped (no email),
  skipped (unsubscribed).
- Mailing Contacts list: the default columns are Odoo's; the linked data are optional columns (Odoo remembers each
  user's choice); filters: linked, companies, has a website, has a social profile; group by source / country.
- `nc_source` records how a mailing contact came in from now on (manual, file import, Contacts, CRM). Rows that
  existed before carry no source and are shown as "Not recorded": nothing is guessed.

## 2a. Sending configurations (Send From) and Last Activity (2026-12-03, R02 / R03)

**Send From** (directly beneath Recipients on the mailing form, and on the individual composer) lists one entry per
ACTIVE outgoing server that has a sender address: `address — server name (host)`. Two servers with the same
address are two entries; choosing one sets BOTH `mail_server_id` and `email_from`, and a key that is not an active
server is refused on the server (no spoofing). **Default Sending Configuration** (Email Marketing settings) is
preselected on new mailings. Send, Send to selected and the queue cron all pass `_action_send_mail`: a mailing whose
configuration was archived or deleted is returned to draft with a chatter note and is never sent through another server.

**Last Activity** on a mailing contact is the newest meaningful message of the contact's OWN chatter (e-mail sent,
e-mail received, note, activity done, message; ties broken by the later id), shown as `Type: description` (the body,
never the auto-subject that equals the contact's name). Planned activities do not count. It is recomputed on post,
receive, edit and delete of a message, one SQL query per batch, and stored, so sorting and filtering stay server-side.
The button opens the contact with `highlight_message_id`, scrolling to that exact message. Upgrade 19.0.1.4.0
backfills every contact (batches of 1000, logged; a second run changes nothing).

## 3. Social profiles (Contacts)

`res.partner.nc_linkedin / nc_facebook / nc_instagram / nc_x`, in that order, people and companies. Stored: a
`https://` / `http://` link, a link typed without its scheme (`https://` added), or a handle (`@` dropped). Refused:
any other scheme (`javascript:`, `data:`...), spaces or markup, a value starting like a spreadsheet formula. The
clickable link is derived and always http(s). The contacts import template (`get_import_templates`) is Odoo's
workbook with LinkedIn, Facebook, Instagram, X (Twitter) inserted after Website (M..T: Website, LinkedIn, Facebook,
Instagram, X (Twitter), Tags, Reference, Notes). Import maps by header, so an older file still imports.

## 4. Dashboard (the landing page of Email Marketing)

All numbers are server-side aggregations of the database's own records (`ncollection.marketing.dashboard`), bounded
(top lists, 50 campaigns, 15 activity rows, a period of at most ten years), for Email Marketing users only (checked
on the server). Test sends are excluded.

| Metric | Definition |
|---|---|
| Sent | traces handed to the mail server (Sent, Delivered, Opened, Replied, Bounced) |
| Delivered | Delivered + Opened + Replied (Odoo's "delivered"); rate = Delivered ÷ (all traces − cancelled), Odoo's own |
| Opened | Opened + Replied: a tracking image was loaded, NOT a guaranteed read; rate = Opened ÷ (all − cancelled − bounced − failed), Odoo's own; "Not tracked" while nothing was ever recorded |
| Clicked | a tracked link was clicked; rate as for Opened (Odoo's clicks ratio) |
| Bounced / Failed | Bounced (rate = Bounced ÷ (all − cancelled − failed), Odoo's own) / Exception |
| Not sent by rule | Cancelled: blacklisted, opted out, duplicate, invalid email |
| Unsubscribed | list opt-outs recorded in the period; rate = Unsubscribed ÷ Delivered |
| Refused marketing | mailing contacts whose email unsubscribed from a mailing that reached them only by inclusion |
| Contacted | an email a mailing was actually SENT to (being on a list is not being contacted); people = distinct emails, companies = distinct company of the linked contact or of the mailing contact |
| Eligible | valid email, not blacklisted, subscribed to at least one list |

A rate whose denominator is 0 is "n/a", never 0. So a campaign shows the same rates here and on its own form.
Periods are the user's own days (their timezone), compared as plain time ranges so the timestamp indexes are used.
Names and companies of linked contacts are shown only for contacts of the user's own companies. Filters: period presets and custom range, campaign, list, status,
owner, contact source, tags; active filters are shown as chips; Reset. KPI cards, the campaign table and the lists
open the real records. Recent activity lists recorded events only (created / scheduled / sent campaigns, contacts
added by import or from Contacts, opt-outs, bounces, failures).

## 5. Security

**Who may use it.** Odoo's one marketing group, `mass_mailing.group_mass_mailing_user`, decides everything (mailings,
lists, contacts, subscriptions, blacklist, templates, A/B, test sends, the dashboard). The tenant Owner implies it
(`ncollection_core` ROLE_IMPLICATIONS, re-synced on every registry load); before this the Owner, who holds neither
`base.group_system` nor `erp_manager` (Option A), was refused the whole app. Anyone else gets it through a custom role
carrying that group (Settings > Roles & Permissions), never through a technical group. The full matrix is in
`TENANT_SETTINGS_COVERAGE.md`.

One tenant = one database: nothing of another tenant is reachable. The wizards run as the user (their access to
contacts and mailings decides; partner record rules apply to the linked data). The dashboard's SQL runs only after
the Email Marketing group check, reads only this database, and is never cached. No email is sent by any of this:
sending stays Odoo's queue.

## 6. Install, upgrade, rollback

Both modules are new and `auto_install`: `ncollection_contacts` with `contacts`, `ncollection_mass_mailing` with
`mass_mailing`. New columns only (`res_partner.nc_*`, `mailing_contact.partner_id / nc_source`) and two relation
tables; no existing row is changed, sources of existing rows stay empty. Rollback: uninstall the two modules (the
columns and relation tables are dropped by Odoo); Odoo's own Email Marketing is unaffected.

## 7. Known limitations

- Opens depend on the recipient loading images; replies only when Odoo matched them to the mailing.
- "From CRM" is recorded only when a future flow sets it; nothing marks CRM-created contacts today.
- Social profiles are not shown in outgoing emails unless a template explicitly uses them.
- Mailing contacts, lists and traces have no company in Odoo: every marketing user of the workspace sees every
  mailing contact's own name and email on the dashboard and in the lists (as in Odoo). Only the LINKED contact's data
  is company-scoped (read with the user's rights).
- Odoo's unsubscribe link also answers a GET; a mail scanner that follows links can trigger it (Odoo's own behaviour;
  the one-click header is a POST).
- A refusal is permanent unless a platform technical administrator clears it.
- Odoo has a single Email Marketing group: there is no separate "manager" level to grant.
- A refused mailing contact cannot be deleted or re-addressed by a marketing user (refused at the ORM): deleting it
  would delete the refusal, since refusals are matched by email. Archive it instead.
- A refusal is never bypassed by another sending path: it suppresses inclusions; a list the person was added to
  AFTER refusing (by hand, by import, or as a new contact row with the same address); and every mailing on another
  model (Contacts, leads, ...), which has no lists of its own. Lists the person was already on BEFORE refusing keep
  Odoo's per-list consent (no global opt-out is invented for them; an administrator re-subscribing such an
  old subscription follows Odoo too). The person's own later subscription to a list
  through a web form is also suppressed: the refusal is permanent until a platform technical administrator clears it.
- The consent tick on Import from Contacts / Select Existing Contacts is a confirmation step, not a consent store:
  it never overrides an opt-out, a refusal or the blacklist, and Odoo's own list subscription tools do not ask it.
- A mailing may target another Odoo model (for example Contacts) with a free domain, as in Odoo; such a mailing
  addresses every matching record of that model, minus the blacklist and every recorded refusal. Lists are the
  supported audience.

## Mailing List Contacts columns (2026-12-03, release four)

The default list ends **Last Activity | Last Activity Date | Open Activity**. Open Activity is a real column on the
Last Activity timestamp (header "Open Activity" / "فتح النشاط"; sorting it sorts by that time), each cell an icon that
opens the exact message (`action_nc_open_last_activity`). Filters: Has a last activity / No recorded activity (a chatter
message to open, or only the creation), plus the type and date filters. Email Blacklisted, Bounce and Opt Out remain
optional columns (hidden by default); nothing about blacklisting, bounces or unsubscribing changed.
