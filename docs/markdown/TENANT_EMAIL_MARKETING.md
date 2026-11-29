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

The audience panel (from lists / added / excluded / duplicates / suppressed / final) counts with the same rule and
the same opt-out list; Preview lists exactly the final contacts. Selections are copied with the mailing. A mailing
that is sending or sent cannot change its audience. Existing and queued mailings (no inclusion or exclusion) resolve
exactly as before.

## 2. Contacts in Email Marketing

- `mailing.contact.partner_id` links a mailing contact to one contact. The contact's data (company, phone, address,
  website, reference, tags, social profiles) is READ through it, live, with the user's own rights
  (`related_sudo=False`): never copied, so it cannot drift. Notes are not exposed (internal, possibly confidential).
- Name and email stay the mailing contact's own: a later change of the contact's email does not silently re-target
  mail (documented choice; re-link to follow it).
- **Import from Contacts** (Mailing List form): pick people (search, filters, select all; people already on the list
  are not offered). Each person is the existing LINKED mailing contact, else an unlinked one with the same email (now
  linked), else a new one. Only a NEW list membership is created; no subscription, opt-out or blacklist entry is
  changed. A report says: added, new, linked, already on the list, skipped (no email).
- Mailing Contacts list: the default columns are Odoo's; the linked data are optional columns (Odoo remembers each
  user's choice); filters: linked, companies, has a website, has a social profile; group by source / country.
- `nc_source` records how a mailing contact came in from now on (manual, file import, Contacts, CRM). Rows that
  existed before carry no source and are shown as "Not recorded": nothing is guessed.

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
| Delivered | Delivered + Opened + Replied (Odoo's "delivered"); rate = Delivered ÷ Sent |
| Opened | Opened + Replied: a tracking image was loaded, NOT a guaranteed read; rate = Opened ÷ Delivered; "Not tracked" while nothing was ever recorded |
| Clicked | a tracked link was clicked; rate = Clicked ÷ Delivered |
| Bounced / Failed | Bounced (rate = Bounced ÷ Sent) / Exception |
| Not sent by rule | Cancelled: blacklisted, opted out, duplicate, invalid email |
| Unsubscribed | list opt-outs recorded in the period; rate = Unsubscribed ÷ Delivered |
| Contacted | an email a mailing was actually SENT to (being on a list is not being contacted); people = distinct emails, companies = distinct company of the linked contact or of the mailing contact |
| Eligible | valid email, not blacklisted, subscribed to at least one list |

A rate whose denominator is 0 is "n/a", never 0. Filters: period presets and custom range, campaign, list, status,
owner, contact source, tags; active filters are shown as chips; Reset. KPI cards, the campaign table and the lists
open the real records. Recent activity lists recorded events only (created / scheduled / sent campaigns, contacts
added by import or from Contacts, opt-outs, bounces, failures).

## 5. Security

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
