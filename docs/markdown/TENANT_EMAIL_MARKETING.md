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
- **One contact** (19.0.1.16.0): a mailing contact and its linked contact are shown and edited as ONE, in the Contacts
  form (see "One contact, one form" below). Name, email, company, country and tags follow an edit made on either side.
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

**Last Activity** on a mailing contact is the newest meaningful message of the contact, whether it was written on the
Contact or on its mailing contact (e-mail sent,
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

**Every sent e-mail is counted, as the Sent folder shows it** (19.0.1.16.0): campaign e-mails, individual e-mails and the
Sent rows of the user's own mailboxes (another member's mailbox is never counted or shown). One e-mail is one row: the
same Message-ID is never counted twice. An e-mail with no recipient (Odoo's digest to a user who has no address) never
left, so it is neither recorded, counted nor listed. One SQL set (`models/sent_emails.py`, `_nc_sent`) feeds the cards, the charts, the
mailing-list figures and the *Sent e-mails* page, so a card's number is the number of rows it opens.

| Metric | Definition |
|---|---|
| Sent | every e-mail that left: campaigns, individual e-mails, the user's Sent folder |
| Delivered | sent, and no failure came back (not a proof of delivery); rate = Delivered ÷ Sent |
| Opened | a tracking image was loaded, or it was answered: NOT a guaranteed read; rate = Opened ÷ the e-mails whose opening can be known (an individual e-mail sent before opening was tracked, or one copy shared by several addresses, is "Opening not known", never "Unread") |
| Clicked | a tracked link was clicked; campaign e-mails only; rate = Clicked ÷ delivered campaign e-mails |
| Bounced / Failed | a failure came back (rate = Bounced ÷ Sent) / the mail server refused it |
| Not sent by rule | Cancelled: blacklisted, opted out, duplicate, invalid email |
| Unsubscribed | list opt-outs recorded in the period; rate = Unsubscribed ÷ delivered campaign e-mails |
| Refused marketing | mailing contacts whose email unsubscribed from a mailing that reached them only by inclusion |
| Contacted | an email a mailing was actually SENT to (being on a list is not being contacted); people = distinct emails, companies = distinct company of the linked contact or of the mailing contact |
| Eligible | valid email, not blacklisted, subscribed to at least one list |

A rate whose denominator is 0 is "n/a", never 0. A campaign's own form keeps Odoo's ratios. The list and tag filters mean
"sent to a contact of that list / with that tag", whichever way it was sent; the campaign, status and owner filters are
about campaigns, so they leave campaign e-mails only.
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

## Sent e-mails, list figures and one contact form (2026-12-29)

### The Sent e-mails page (`/odoo/sent-emails`)
The dashboard opens on **Campaign performance**: a header with the period, the number of campaigns and when the figures were
read, then six cards on one line (three on a narrow page, two on a phone). Each card has its rate and a small line of the same
period from the server (`trend`: one point per day, week or month, 0 where nothing happened), so a card's line always adds up
to its figure. Numbers count up only where the reader's system allows motion.

**Mailing Lists** shows each list's name on a band of the company's colour, laid at 70% (`--brand`; the mark beside it is the company's second
colour, or saffron). The text turns dark on a light colour by itself. The row is laid out from its own width, so an open
sidebar or a phone never makes two columns overlap; Odoo's second "Contacts" number, a repeat of Total Contacts, is hidden.

A dashboard card (and "E-mails Sent" on a mailing list) opens the e-mails themselves, not a status list: rows on one side,
the chosen e-mail on the other with its content and, **under it, its status per recipient** (sent, opened, clicked, answered,
not delivered + the server's reason, each with its time). Tabs by status, search by recipient or subject. Content is shown
in the same sandboxed frame as the mail workspace, remote images blocked until asked for. A campaign e-mail's content is
rebuilt for that recipient from the campaign (campaign rows keep no body); when the reader may not open the source record the
content is withheld. The Sent folder of the mail workspace shows the same status block.

### Mailing lists
"E-mails Sent" counts every e-mail sent to the list's contacts, campaigns and individual e-mails; Odoo's "Mailings" is
labelled "Campaigns". The bounce rate counts a contact whose last e-mail, of either kind, did not arrive.

### One contact, one form
`mailing.contact` stays Odoo's record (list memberships, opt-outs, campaign traces hang on it), but nobody works in it any more:
* a row or card of Mailing List Contacts, and every link to a mailing contact, opens the Contacts form itself
  (`base.view_partner_form`), with the arrows walking the same list; an unlinked row follows R03, except that a single
  Contact with the same e-mail is shown (and still never linked on the e-mail alone);
* the form's history shows the messages written on both records; nothing is moved or rewritten;
* name, e-mail, company, country and tags follow an edit on either side, as the user, only where the link is one to one.
  Contacts of users and companies are never changed from a mailing contact. Consent stays per e-mail address: an opt-out
  or a refusal still protects the old address and is never lifted by an edit. Differences that existed before the upgrade
  are left as they are until someone edits the contact;
* subscriptions and opt-outs stay reachable from the form's **Email Marketing** button.

## Email Status column (2026-12-29)

Mailing List Contacts, right after WhatsApp: the state of the **last** e-mail sent to the contact, campaign or individual
(`models/email_tracking.py`). Shown by default, switched on and off from the list's column menu; five filters go with it.

| State | Meaning |
|---|---|
| (empty) | no e-mail was ever sent to this contact |
| Unread | sent, its picture was not loaded so far |
| Read | its picture was loaded (or a campaign link was clicked) |
| Replied + Read | the contact answered it |
| Not delivered | bounced, or refused by the mail server |
| E-mail sent | sent, but nobody can know whether it was opened: sent before this feature, or one copy shared by several addresses (To + Cc) |

- Campaign e-mails: Odoo's own `mailing.trace`. Individual e-mails (Send Email, the mail workspace composer) now carry a
  tracking picture of their own and one `nc.email.track` row per recipient; no other application e-mail is touched.
- A reply read from a mailbox (IMAP) now marks the campaign trace it answers as replied too; before, only mail entering
  through Odoo's gateway did. An automatic answer is not a reply.
- An opening is a loaded picture, not proof of reading: a program that blocks pictures shows "Unread" for a read e-mail, and
  a privacy proxy may show "Read" for an unread one. A signed-in user looking at the Sent copy is not an opening.

## Owner directive five (2026-12-13): R04-R11

Modules: `ncollection_contacts` (19.0.x, R04 wording), `ncollection_mass_mailing` **19.0.1.11.0**, `ncollection_core`
19.0.1.55.0 (column menu entry). No new dependency, no Odoo / OCA source change.

### R04 Account Owner, inline
* The field is Odoo's own `res.partner.user_id` (labelled **Account Owner**, Arabic **مالك الحساب**); the mailing
  contact's `nc_owner_id` is the same value (stored, inverse to the linked contact). No second owner field.
* Contacts and Mailing List Contacts lists are `multi_edit`: select the row(s), click the cell, pick an internal user
  (`share = False`; no create, no open). Odoo asks its usual confirmation and saves. The existing owner rule
  (`_nc_check_owner_change`, active internal users only) runs on every write.

### R05 Dashboard: Recent Incoming Emails & Replies
* At most **5** rows, newest first (`inbox_feed.PAGE`, capped server-side, offset always 0); **Open the full Inbox**
  opens the mail workspace (or the message list when that module is absent).
* The filters (kind, mailbox, start, end) are saved per user in `res.users.settings.nc_inbox_filters` (Json) every time
  they change and restored on every visit and refresh. Unknown values are dropped, not stored.

### R06 / R07 Templates: one library, two kinds kept apart
Odoo 19 has two template kinds, and they are not the same thing:

| Kind | Model | Rendered with | Used by |
|---|---|---|---|
| Campaign template | `mailing.mailing` with `favorite = True` | QWeb (`body_html`) | campaign editor ("Favourite"), the individual composer (new) |
| Message template | `mail.template` | inline / QWeb per field | Odoo's composer `template_id` |

They are **not merged** (different models, fields, rendering engines and access rules; converting one into the other
would lose data). Instead:
* the individual composer (`mail.compose.message`, comment mode, on a mailing contact or a contact) gets **Campaign
  template** (`nc_mailing_template_id`): choosing one renders its subject (inline) and body (QWeb) for the recipient
  through Odoo's own `_render_field`, placeholders resolved; everything stays editable; sender and attachments are
  untouched.
* **Email Marketing > Configuration > Templates > Manage Templates** = the campaign library (create, edit, duplicate,
  archive, delete, search, preview: Odoo's own mailing form); **Message Templates** = `mail.template` of contacts.

### R08 Mailing List Contacts columns
* Every column of the list is optional, so Odoo's ⇄ column menu lists every active column (Email, Company Name, Open
  Activity were missing).
* The ⇄ menu starts with **Manage, pin and order columns…**: the existing Manage Columns dialog
  (`ncollection.list.column.pref`, also in the gear menu): show / hide, order, width, **pin** (up to 6, sticky on the
  start side: left in LTR, right in RTL), per user or company default, reset. Verified in the browser in EN and AR,
  and after a reload.
* **"Mailing Contact Properties" / the property named "1"**: that section is Odoo's `mailing.contact.properties`
  field, whose definition lives on the mailing list (`properties.base.definition`, Odoo 19). Every LOCAL database has
  an empty definition, so the property exists only in production data. Not touched (no authorisation to read
  production). Safe procedure, for approval: (1) read-only: list the definition and count contacts whose value for
  that property is set; (2) if 0 and nobody owns it, remove it from the definition in the UI (Odoo drops the key; no
  contact record is deleted); (3) if values exist, rename it instead and keep the data.

### R09 Campaign activity on each recipient
`models/mailing_trace_activity.py`. Source: Odoo's `mailing.trace` (one per recipient per mailing).

| Event | From | Note |
|---|---|---|
| sent | `pending` / `sent` / `open` / `reply` (and `bounce` with a send time) | Odoo labels `sent` "Delivered" but sets it when the SMTP server ACCEPTS the message; recorded as **sent (accepted by the mail server)**, never as delivered |
| opened / clicked / replied | `open_datetime` / `links_click_datetime` / `reply_datetime` | event time used |
| bounced / failed | `trace_status` `bounce` / `error` (+ failure type) | |

* `cancel`, `outgoing`, `process` (skipped, unsubscribed, blacklisted, not attempted) record **nothing**; test traces
  are ignored.
* One log note per (trace, event) in the recipient's chatter (`mailing.contact` or `res.partner`): no e-mail, no
  follower notified. A partial unique index `mail_message (nc_trace_id, nc_trace_event)` makes it idempotent and
  retry-safe; a second worker or a re-queue records nothing twice.
* Last Activity (Date / Type / Summary) is recomputed by the existing engine from the chatter, newest event first by
  the EVENT's time, so an older event processed later never overwrites a newer one. New types: Campaign e-mail sent /
  opened / link clicked / reply received / bounced / failed.
* Asynchronous: a trace is only MARKED (`nc_activity_pending`) inside the sending transaction; the cron
  *Email Marketing: record campaign activity on recipients* (every 5 minutes) records batches of 500 and commits per
  batch. Migration 19.0.1.11.0 queues the existing traces once (history back-filled).
* Individual e-mails are already in the chatter (they ARE messages): one architecture for both.
* Tested with 500 recipients (10 skipped), retries and a late older event. No real e-mail is sent by the tests.

### R10 / R11 One contact, Mailing Lists in the form and in the import
* **New Contact** / **Import Contacts** in Mailing List Contacts open the complete Contacts form and Odoo's Contacts
  import (every standard, custom and module field, found by Odoo itself; nothing hardcoded). From inside a list, that
  list is pre-selected.
* Canonical record: the contact (`res.partner`); its mailing contact is created or linked by the same rule as
  *Import from Contacts* (linked > same e-mail unlinked > new). An import row whose e-mail matches **exactly one**
  existing contact updates it (no duplicate); several matches = created as Odoo does (nothing guessed).
* **Mailing Lists** on the contact form (`nc_mailing_list_ids`, many2many tags, Email Marketing users): add / remove
  memberships; adding a list the e-mail opted out of, or refused marketing, is refused with the list named.
* **Import column "Mailing Lists"** (`nc_mailing_lists_import`): names separated by **`|`**, e.g.
  `UAE Buyers | European Buyers`. Rules: additive (a blank cell or an omitted list never removes a membership); each
  name must match exactly one existing list (case-insensitive), else the row is refused with the name (Odoo's import
  shows the row); lists are never created; no duplicate membership; an unsubscribed e-mail is never re-subscribed.
  Template *Import Template for Contacts with Mailing Lists* is offered next to Contacts' own.
* Tested: 500 rows through Contacts, 500 through Email Marketing, unknown / ambiguous names, blank cell, opt-out.

### Upgrade notes
* `-u ncollection_core,ncollection_contacts,ncollection_mass_mailing,ncollection_mass_mailing_product` (+
  `ncollection_payroll` where installed), then the release's translation reload (`--i18n-overwrite` on those modules):
  a plain `-u` keeps the Arabic that already exists, so "Contact Owner" would stay "المسؤول عن جهة الاتصال".
* The R09 back-fill writes one note per recorded event of every existing trace: on a database with many campaigns,
  expect the first cron runs to take a while (500 traces per batch).

### Limitations
* "Delivered" is never recorded: Community has no reliable delivery confirmation (no provider webhooks wired).
* The mail workspace's own composer ("Write message") needs a mailbox membership and is a different screen; the
  campaign template picker is on Odoo's composer ("Send e-mail").
* Manage Templates uses Odoo's mailing list view (it shows the mailing statistics columns).

### Release notes: contacts import behaviour (directive five, final candidate)
- **An import row merges into an existing contact** when its e-mail matches exactly ONE contact the importing
  user can see and that is not protected (a user's, a company's or a platform proxy's partner): only the
  non-empty cells update it; blank cells never erase. Two people sharing one mailbox therefore end up as one
  contact; import them with distinct e-mails, or create the second by hand. Several matches -> a new contact.
- **Column header renamed**: "Contact Owner" is now "Account Owner". A file from before this release with a
  "Contact Owner" header is not mapped automatically; pick the field once in the import screen (Odoo remembers it).

## Email Marketing four + REQ-05 (2026-12-17)

### R01-R04
- **R01** Mailing List Contacts columns: the column manager shows exactly the columns the table shows; frozen (pinned)
  columns hold while the table scrolls horizontally (LTR and RTL); "Save for me" persists per user and database.
- **R02** the Mailing List Contacts list offers only **New** and **Import** (Odoo's "Add to List" appears only with a
  selection). Both open the complete Contacts form / import; a user without the right to create contacts gets the
  mailing contact form / import instead (never an access error).
- **R03** clicking a mailing contact opens its linked Contact. An unlinked row is **never** linked on e-mail alone: it
  opens a prefilled new Contact whose save links exactly that row (memberships, consent, opt-outs and history kept), or,
  when contacts with the same e-mail exist, the mailing contact form with the candidates shown and the existing
  Contact field for a manual link. The Contact form shows an **Email Marketing** smart button.
- **R04** Recent Incoming Emails & Replies: at most 5 rows chosen server-side after the filters; filters persist per user
  (`res.users.settings`); each message is classified once (`nc_kind`: outgoing, bounce, auto-reply, reply, new; the
  subject is never used). Outgoing and bounce rows are not hidden: they are classified and shown under their own kind.

### REQ-05: one record of what was sent
- **Outgoing index.** Every e-mail Odoo hands to a mail server from a mailbox's address (Contact / Mailing Contact
  "Send Email", replies, campaigns, the workspace composer) gets ONE outgoing row in that mailbox's **Sent** view
  (`nc_origin`). The row is written after the server accepted it; a refused submission is a **failed** row, a successful
  retry turns that same row to sent. A mailbox only receives mail sent in its own company (or a company-less mailbox);
  an address shared by several companies with no clear owner is never guessed. Campaign rows keep no body.
- **Internal Sent view vs the provider's Sent folder.** Sent is what this database recorded. The provider's own Sent
  folder (synced by IMAP) holds copies of the same e-mails: a copy whose Message-ID (or, without one: same mailbox,
  subject, recipients, within 10 minutes, exactly one match) matches a recorded row is noted on it (`nc_provider_copy`) and
  not listed twice; an unmatched copy is kept. Nothing crosses mailboxes; distinct messages are never merged.
- **Statistics.** Source filter All (default) / Campaign / Individual. Individual e-mails count sent (accepted by the
  server), bounced, failed and queued. All = campaign + individual, each e-mail once. The definitions in force are those of
  section 4 (19.0.1.16.0): openings of individual e-mails are known since 19.0.1.15.0, clicks are not measured for them.
- **Contact activity.** A sent e-mail is logged once on the recipient Contact and its mailing contacts (Last Activity
  type "Email sent"); company-sent mail is never classed as an incoming reply.
- **Bounces.** Only a proven permanent failure counts: a delivery report from a mail system (MAILER-DAEMON / postmaster
  sender or the null Return-Path) with `Action: failed` / `5.x.x` or `X-Failed-Recipients`. It marks this mailbox's own
  outgoing row, the campaign trace and the Contact e-mail notification of the named recipients only. Delays (4.x.x),
  auto-replies and genuine replies are kept apart. A forged "report" from an ordinary sender changes nothing.
- **Backfill.** A cron (every 15 minutes, 500 per batch, resumable cursor in `ncollection_mail_workspace.backfill_sent`)
  indexes earlier sent Contact e-mails and campaign traces with a reliable identity (Message-ID, unique mailbox, same
  company), then marks provider copies already synced. Idempotent; nothing is fabricated or overwritten; it switches
  itself off when done, and waits (marks nothing done) while no mailbox exists.

### Release script failure path
The release script restarts every container it stopped on ANY exit (error, gate failure, signal), never while a
migration container (`nc-mig-<db>`) still runs; each migration has a timeout. Gates compare against a FINAL snapshot
taken while the platform is stopped, so mail that arrived after the baseline backup is reported in `drift.txt`, never
mistaken for migration damage; the baseline stays untouched. Drilled on a disposable stack: failed migration, failed
gate, timeout, killed script.

Measured on the Fresh Origin rehearsal copy: the 700 provider Sent-folder messages were written in webmail / a mail
client (provider Message-IDs, none from Odoo) and are distinct e-mails, kept and listed. The duplicates were 342
**Inbox** copies of Odoo-sent Contact e-mails (the mailbox's own address was a recipient): the same Message-ID in the
same mailbox is one e-mail in ANY folder, so those copies are noted on the recorded row and hidden from the list
(kept, never deleted). The weaker no-Message-ID match applies to the Sent folder only.
