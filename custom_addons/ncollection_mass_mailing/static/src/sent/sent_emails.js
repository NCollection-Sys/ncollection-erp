/** @odoo-module **/
// The e-mails behind a dashboard card: the list on one side, the e-mail as it was sent on the other, its status under
// its content. The rows, the total and the content are the server's (nc_sent_emails / nc_sent_email, read as the user).
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";
import { formatInteger } from "@web/views/fields/formatters";
import { emailStatePills } from "../contact/email_state_field";
import { emailFrameDoc, hasRemoteImages } from "./email_frame";
import { NcEmailRecipients, shortDateTime } from "./email_recipients";

const MODEL = "ncollection.marketing.dashboard";
const STATUSES = [
    ["sent", _t("All sent")], ["delivered", _t("Delivered")], ["opened", _t("Opened")], ["unread", _t("Unread")],
    ["unknown", _t("Opening not known")], ["clicked", _t("Clicked")], ["replied", _t("Replied")],
    ["bounced", _t("Bounced")], ["failed", _t("Failed")],
];

export class NcSentEmails extends Component {
    static template = "ncollection_mass_mailing.SentEmails";
    static components = { NcEmailRecipients };
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.ui = useService("ui");
        const asked = this.props.action?.context?.nc_sent || {};
        this.filters = asked.filters || { period: "last_30" };
        this.title = asked.title || ""; // the mailing list it was opened from
        this.statuses = STATUSES;
        this.state = useState({
            status: asked.status || "sent", search: "", rows: [], total: 0, period: null, loading: true, error: "",
            openKey: false, email: null, showRemote: false, pane: "list",
        });
        onWillStart(() => this.load());
    }

    // ---------------------------------------------------------------- the list
    async load(append = false) {
        const s = this.state;
        const ticket = (this.ticket = (this.ticket || 0) + 1);
        s.loading = true;
        s.error = "";
        try {
            const res = await this.orm.call(MODEL, "nc_sent_emails", [this.filters], {
                status: s.status, search: s.search, offset: append ? s.rows.length : 0, limit: 50,
            });
            if (ticket !== this.ticket) {
                return; // an older answer arriving after a newer request is ignored
            }
            s.rows = append ? [...s.rows, ...res.rows] : res.rows;
            s.total = append ? s.total : res.total;
            s.period = res.filters;
        } catch (error) {
            if (ticket === this.ticket) {
                s.error = error.data?.message || String(error);
            }
        } finally {
            if (ticket === this.ticket) {
                s.loading = false;
            }
        }
        if (!append && ticket === this.ticket) {
            Object.assign(s, { openKey: false, email: null, pane: "list" });
            if (s.rows.length && !this.ui.isSmall) {
                await this.open(s.rows[0].key);
            }
        }
    }
    setStatus(status) {
        this.state.status = status;
        return this.load();
    }
    onSearch(ev) {
        this.state.search = ev.target.value;
        return this.load();
    }

    // ---------------------------------------------------------------- one e-mail
    async open(key) {
        const s = this.state;
        Object.assign(s, { openKey: key, email: null, showRemote: false, pane: "read" }); // never the previous e-mail
        let email;
        try {
            email = await this.orm.call(MODEL, "nc_sent_email", [key]);
        } catch (error) {
            email = { error: error.data?.message || String(error) };
        }
        if (s.openKey === key) {
            s.email = email;
        }
    }
    back() {
        this.state.pane = "list";
    }
    openCampaign(campaign) {
        return this.action.doAction({ type: "ir.actions.act_window", res_model: "mailing.mailing", res_id: campaign.id,
                                      views: [[false, "form"]] });
    }

    // ---------------------------------------------------------------- formatting
    frameDoc(body) {
        return emailFrameDoc(body, { own: true, showRemote: this.state.showRemote });
    }
    get hasRemote() {
        return !this.state.showRemote && hasRemoteImages(this.state.email?.body, true);
    }
    num(value) {
        return formatInteger(value || 0);
    }
    when(value) {
        return shortDateTime(value);
    }
    pills(row) {
        return emailStatePills(row.state);
    }
    to(row) {
        const names = row.names.join(", ") || _t("(no recipient)");
        return row.more ? `${names} +${row.more}` : names;
    }
    fileUrl(file) {
        return `/web/content/${file.id}?download=true`;
    }
}

registry.category("actions").add("ncollection_mass_mailing.sent_emails", NcSentEmails);
