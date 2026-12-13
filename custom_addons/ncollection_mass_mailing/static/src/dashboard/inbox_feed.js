/** @odoo-module **/
// Requirement 08: "Recent Incoming Emails & Replies" (replaces only the "Emails sent over time" chart).
// Real incoming mail only (ncollection.marketing.dashboard.nc_inbox_feed), newest first, receiving mailbox on every
// row, filters, paging, refreshed every minute while the page is open (stopped when it closes).
import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";
import { formatDateTime, deserializeDateTime } from "@web/core/l10n/dates";

export class NcInboxFeed extends Component {
    static template = "ncollection_mass_mailing.InboxFeed";
    static props = {};

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ rows: [], loading: true, error: "", mailboxes: [], configured: true,
                                hasMore: false, offset: 0, filters: { kind: "", mailbox: "", date_from: "", date_to: "" } });
        onWillStart(() => this.load());
        this.timer = setInterval(() => this.load({ silent: true }), 60000);
        onWillUnmount(() => clearInterval(this.timer));
    }
    async load({ silent = false, offset = 0 } = {}) {
        if (!silent) {
            this.state.loading = true;
        }
        try {
            const res = await this.orm.call("ncollection.marketing.dashboard", "nc_inbox_feed",
                [this.loaded ? { ...this.state.filters } : null]);
            this.loaded = true;
            if (res.filters) {
                Object.assign(this.state.filters, res.filters);   // the user's saved choice, restored
            }
            this.state.rows = res.rows;   // at most five (directive five, R05): the server caps it
            this.state.mailboxes = res.mailboxes;
            this.state.configured = res.inbound_configured;
            this.state.hasMore = res.has_more;
            this.state.offset = offset;
            this.state.error = "";
        } catch (e) {
            this.state.error = e.data?.message || String(e);
        }
        this.state.loading = false;
    }
    setFilter(name, value) {
        this.state.filters[name] = value;
        this.load();
    }
    async openInbox() {
        const action = await this.orm.call("ncollection.marketing.dashboard", "nc_inbox_action", []);
        this.action.doAction(action);
    }
    when(row) {
        return formatDateTime(deserializeDateTime(row.date));
    }
    kindLabel(row) {
        return row.is_reply ? _t("Reply") : _t("New");
    }
    async open(row) {
        const action = await this.orm.call("ncollection.marketing.dashboard", "nc_open_message", [row.id]);
        this.action.doAction(action);
    }
}
