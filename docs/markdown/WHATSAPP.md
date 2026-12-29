# WhatsApp

An application of its own: write to customers from any document, answer them inside Discuss, and let the system send
confirmations and reminders. It works through **Meta's official WhatsApp Cloud API** only. The behaviour follows the
WhatsApp app of Odoo 19/20 as seen on Odoo's public demo and described in its public documentation; that app is Odoo
Enterprise, so **no line of it was read or copied**: the code here is ours (LGPL).

Module `ncollection_whatsapp`, sold on its own (`NATIVE_SOLD_APPS`), plus five companions that install themselves
beside the application they serve.

## 1. What is there, compared with Odoo

| Odoo has | Here |
|---|---|
| WhatsApp Business Accounts: ids, token, secret, callback address, verify token, companies, notified people, status | the same, plus a **test account** that needs nothing from Meta |
| Test Credentials, Synchronize Templates, Register Phone (PIN) | the same |
| Message Templates: applies to, category, language, header (text, picture, video, document, location), footer, up to 10 buttons, variables, users, quality, status | the same |
| Submit for Approval, Preview, Reset to Draft, Allow Multi, Messages counter | the same |
| Ready templates | up to 15 kinds, each in **English and Arabic**, for the applications the workspace has |
| Interactive Templates (list, reply buttons, link) | the same |
| Messages list with status, reason, retry, graph | the same |
| Blocklist, "stop" from the customer | the same; "stop" / "توقف" blocks, "start" / "ابدأ" opens again |
| WhatsApp button on every document, preview, typed texts, file, invalid number warning, many at once | the same |
| The message in the document's history, red when it failed; failures in the messages menu | the same |
| Conversations in Discuss under their own heading, 24-hour rule, templates and choices from the composer, files, voice, reactions, replies, blue ticks | the same |
| An answer within 15 days goes to who wrote; otherwise to the account's people | the same |
| Server action / automation "Send WhatsApp" | the same |
| Delivery confirmation | `ncollection_whatsapp_stock`: chosen on the operation type |
| Meeting reminder | `ncollection_whatsapp_calendar`: a reminder of type WhatsApp |
| Event confirmation and reminder | `ncollection_whatsapp_event`: in the event's communication |
| Payment follow-up | `ncollection_whatsapp_closing`: a template on each reminder level; also reaches a customer with no e-mail |
| Shop receipt | `ncollection_whatsapp_pos`: a WhatsApp button on the receipt page |
| Payment link | the *Portal Link* variable: the customer opens the invoice and pays there |

### Not there, and why

| Odoo has | Why not |
|---|---|
| "Connect" with one click | it goes through Odoo's own servers and Meta partner account. The ids are typed once instead |
| Abandoned shop cart | the workspaces have no online shop |
| Sign, Planning, Frontdesk, Referrals, Marketing Automation, Social | Enterprise applications this system does not have |
| WhatsApp Flows (forms inside WhatsApp) | not built; the interactive messages cover choices, replies and links |

## 2. Trying it

WhatsApp > Configuration > WhatsApp Business Accounts > New, keep **Test**, *Test Connection*. Templates are approved at
once, messages are marked delivered, and *Simulate a Customer's Message* writes the answer a customer would send. Nothing
leaves the server and nothing is charged. A yellow line on the account and in the sending window says so.

## 3. Going live

The customer does this in their own Meta account; nobody sends the token or the secret by e-mail or chat.

1. A Meta Business account, an app of type Business with the product WhatsApp, and a number that is **not** in use in
   the WhatsApp phone application.
2. A system user with a permanent token and the permissions `whatsapp_business_messaging`,
   `whatsapp_business_management` and `business_management`.
3. In the account here: **Live**, App ID, App Secret, Phone Number ID, WhatsApp Business Account ID, Access Token, then
   *Test Connection*. *Register Phone* once, if Meta shows the number as not registered.
4. In Meta, WhatsApp > Configuration: the callback address and the verify token shown on the account, then subscribe to
   `messages`, `message_template_status_update`, `message_template_quality_update`, `template_category_update` and
   `account_update`.
5. Submit the templates. Meta usually answers within minutes, at most within a day or so.

**Cost.** Meta charges the customer's own account per delivered template, by country and category, and may ask for a
payment method; its price list changes, so read it there. A new business starts with a small daily limit of people it may
write to first. Neither passes through this system.

## 4. How a message travels

- It is written in the document's history and in `ncollection.whatsapp.message` within the user's transaction, and sent
  only after the commit: up to five at once directly, more by the queue (`cron_send_queue`).
- The attempt is committed **before** Meta is called and the result after it. A server that stops in the middle leaves a
  message that is marked failed, never one that is sent twice. An answer that did not come in time is treated the same.
- Only a refusal Meta calls temporary (too fast, busy) is repeated, five times at growing intervals.
- Updates arrive in any order and more than once: a message is recorded once by its WhatsApp number, and a status never
  goes backwards.
- An automatic message (delivery, reminder) that cannot be sent is logged and never stops the work it belongs to.

## 5. Security

- The token and the App Secret live in `ncollection.whatsapp.secret`, a model with **no access rule for anybody**; the
  form can only replace them. Error texts of Meta are cleaned of both before they are stored.
- The webhook answers only to Meta's signature (`X-Hub-Signature-256`, compared in constant time over the raw body) with
  the secret of a live account of that database, and then only for that account's own number. A test account is never
  reached from outside. Bodies over 4 MB are refused.
- Files are fetched only from Meta's own hosts, over https, without following redirects.
- Conversations are private channels: members only. The customer is never a member, so a portal login can never write as
  the company.
- Sending from a document needs the right to read it. A template can be limited to people and follows the account's
  companies. A variable cannot lead to a closed field, to a password or to a technical model.
- Without the application in the plan: no menu, no button, and every call is refused at the server.
- Rights: **WhatsApp / Administrator** configures; every internal user may send an approved template. The Owner holds it.

## 6. Models

`ncollection.whatsapp.account`, `.secret`, `.template`, `.template.variable`, `.template.button`, `.interactive`,
`.interactive.button`, `.message`, `.blocklist`; `discuss.channel` of type `whatsapp`; `mail.message` of type
`whatsapp_message`; `mail.notification` of type `whatsapp`. Meta's API version is `v24.0`, changed with the system
parameter `ncollection_whatsapp.graph_version`.

## 7. Proof

`make test m=ncollection_whatsapp`, and the same for each companion. The tests cover sending, refusals, repetition,
conversations, the signature, the plan and the rights, with a stand-in for Meta. **It has not been run against Meta's
servers**: that needs a customer's own account.
