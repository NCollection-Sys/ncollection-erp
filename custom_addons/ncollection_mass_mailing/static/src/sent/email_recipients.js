/** @odoo-module **/
// Under the content of a sent e-mail: its status, one line per recipient (models/sent_emails.py).
import { Component } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { deserializeDateTime, formatDateTime } from "@web/core/l10n/dates";
import { localization } from "@web/core/l10n/localization";
import { emailStatePills } from "../contact/email_state_field";

/** The user's own date and time format, without the seconds. */
export function shortDateTime(value) {
    return value
        ? formatDateTime(deserializeDateTime(value), { format: localization.dateTimeFormat.replace(/:ss/, "") })
        : "";
}

export class NcEmailRecipients extends Component {
    static template = "ncollection_mass_mailing.EmailRecipients";
    static props = { recipients: Array };

    pills(recipient) {
        return emailStatePills(recipient.state);
    }
    steps(r) {
        return [
            { icon: "fa-paper-plane-o", label: _t("Sent"), at: r.sent_on },
            { icon: "fa-envelope-open-o", label: _t("Opened"), at: r.opened_on },
            { icon: "fa-mouse-pointer", label: _t("Clicked"), at: r.clicked_on },
            { icon: "fa-reply", label: _t("Replied"), at: r.replied_on },
        ].filter((step) => step.at).map((step) => ({ ...step, at: shortDateTime(step.at) }));
    }
}
