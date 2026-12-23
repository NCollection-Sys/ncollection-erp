/** @odoo-module **/
// Mail workspace: mailboxes + folders sidebar, message list, reading pane.
// Every call goes to nc.mail.message as the user; the server checks
// membership of the mailbox for every read and every action.
import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

const KIND_ICON = {
    inbox: "fa-inbox", drafts: "fa-pencil-square-o", scheduled: "fa-clock-o", sent: "fa-paper-plane-o",
    spam: "fa-ban", trash: "fa-trash-o", archive: "fa-archive", custom: "fa-folder-o",
};
const KIND_ORDER = ["inbox", "drafts", "scheduled", "sent", "spam", "trash", "archive", "custom"];

export class NcMailWorkspace extends Component {
    static template = "ncollection_mail_workspace.Workspace";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        const params = this.props.action?.params || {};
        this.state = useState({
            loading: true, mailboxes: [], isManager: false, unjoined: [],
            mailboxId: params.mailbox_id || false, kind: "inbox", folderId: false,
            search: "", flt: "", rows: [], hasMore: false, offset: 0,
            selected: new Set(), openId: params.message_id || false, thread: [],
            showRemote: false, mobilePane: params.message_id ? "read" : "list",
        });
        this.KIND_ICON = KIND_ICON;
        onWillStart(async () => {
            await this.loadState();
            await this.loadList();
            if (this.state.openId) {
                await this.openMessage(this.state.openId);
            }
        });
        this.timer = setInterval(() => this.refresh(true), 60000);
        onWillUnmount(() => clearInterval(this.timer));
    }

    // ---------------------------------------------------------------- data
    async loadState() {
        const res = await this.orm.call("nc.mail.message", "nc_workspace_state", []);
        this.state.mailboxes = res.mailboxes.map((b) => ({
            ...b, folders: [...b.folders].sort((a, c) => KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(c.kind)),
        }));
        this.state.isManager = res.is_manager;
        this.state.unjoined = res.unjoined || [];
        this.state.loading = false;
    }

    async loadList(append = false) {
        const s = this.state;
        const res = await this.orm.call("nc.mail.message", "nc_list", [], {
            mailbox_id: s.mailboxId, kind: s.folderId ? false : s.kind, folder_id: s.folderId,
            search: s.search, flt: s.flt, offset: append ? s.offset : 0, limit: 50,
        });
        s.rows = append ? [...s.rows, ...res.rows] : res.rows;
        s.offset = s.rows.length;
        s.hasMore = res.has_more;
        if (!append) {
            s.selected = new Set();
        }
    }

    async refresh(silent = false) {
        try {
            await this.loadState();
            await this.loadList();
        } catch (e) {
            if (!silent) {
                throw e;
            }
        }
    }

    get unifiedUnread() {
        return this.state.mailboxes.reduce(
            (n, b) => n + (b.folders.find((f) => f.kind === "inbox")?.unread || 0), 0);
    }

    // system folders are named by kind in the user's language; a custom (server) folder keeps its own name
    kindLabel(kind) {
        return { inbox: _t("Inbox"), drafts: _t("Drafts"), scheduled: _t("Scheduled"), sent: _t("Sent"),
            spam: _t("Spam"), trash: _t("Trash"), archive: _t("Archive") }[kind] || kind;
    }

    folderLabel(f) {
        return f.kind === "custom" ? f.name : this.kindLabel(f.kind);
    }

    get currentTitle() {
        const s = this.state;
        if (s.folderId) {
            for (const b of s.mailboxes) {
                const f = b.folders.find((x) => x.id === s.folderId);
                if (f) {
                    return `${this.folderLabel(f)} — ${b.email}`;
                }
            }
        }
        const label = this.kindLabel(s.kind);
        const box = s.mailboxes.find((b) => b.id === s.mailboxId);
        return box ? `${label} — ${box.email}` : `${label} — ${_t("All mailboxes")}`;
    }

    get connectedAny() {
        return this.state.mailboxes.some((b) => b.state !== "not_connected");
    }

    // ------------------------------------------------------------ navigation
    async selectUnified(kind) {
        Object.assign(this.state, { mailboxId: false, folderId: false, kind, openId: false, thread: [] });
        await this.loadList();
    }

    async selectFolder(box, folder) {
        Object.assign(this.state, { mailboxId: box.id, folderId: folder.kind === "custom" ? folder.id : false,
            kind: folder.kind, openId: false, thread: [] });
        await this.loadList();
    }

    async onSearch(ev) {
        this.state.search = ev.target.value;
        await this.loadList();
    }

    async setFilter(flt) {
        this.state.flt = this.state.flt === flt ? "" : flt;
        await this.loadList();
    }

    async openMessage(id) {
        const row = this.state.rows.find((r) => r.id === id);
        if (row && row.direction === "out" && ["draft", "failed"].includes(row.state)) {
            return this.openComposer(id);
        }
        const res = await this.orm.call("nc.mail.message", "nc_read_message", [[id]]);
        this.state.openId = id;
        this.state.thread = res.thread;
        this.state.showRemote = false;
        this.state.mobilePane = "read";
        if (row) {
            row.is_read = true;
        }
    }

    backToList() {
        this.state.mobilePane = "list";
    }

    frameDoc(body) {
        let html = body || "";
        if (this.state.showRemote) {
            html = html.replace(/data-nc-remote-src=/g, "src=");
        }
        // a link opened from received mail never gets a handle on this window, nor learns where it came from
        html = html.replace(/<a\b/gi, '<a rel="noopener noreferrer"');
        const dir = document.documentElement.dir || "ltr";
        return `<!DOCTYPE html><html dir="${dir}"><head><meta charset="utf-8">
<meta name="referrer" content="no-referrer"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data: cid: ${this.state.showRemote ? "https: http:" : ""}; style-src 'unsafe-inline'">
<base target="_blank"><style>body{font-family:system-ui,sans-serif;font-size:14px;margin:8px;word-wrap:break-word}
img{max-width:100%;height:auto}</style></head><body>${html}</body></html>`;
    }

    hasRemote(body) {
        return /data-nc-remote-src=/.test(body || "");
    }

    // ------------------------------------------------------------ selection
    toggleSelect(id, ev) {
        ev.stopPropagation();
        const sel = new Set(this.state.selected);
        sel.has(id) ? sel.delete(id) : sel.add(id);
        this.state.selected = sel;
    }

    toggleAll() {
        const all = this.state.rows.map((r) => r.id);
        this.state.selected = this.state.selected.size === all.length ? new Set() : new Set(all);
    }

    get selectedIds() {
        return [...this.state.selected];
    }

    async bulk(method, ...args) {
        const ids = this.selectedIds.length ? this.selectedIds : (this.state.openId ? [this.state.openId] : []);
        if (!ids.length) {
            return;
        }
        await this.orm.call("nc.mail.message", method, [ids, ...args]);
        if (["nc_trash", "nc_spam", "nc_move"].includes(method)) {
            this.state.openId = false;
            this.state.thread = [];
        }
        await this.refresh();
    }

    async toggleStar(row, ev) {
        ev.stopPropagation();
        await this.orm.call("nc.mail.message", "nc_set_star", [[row.id], !row.starred]);
        row.starred = !row.starred;
    }

    // ------------------------------------------------------------- compose
    async openComposer(id) {
        // REQ-002: a draft re-opens in the composer it was written in (reply / forward: the plain e-mail editor)
        const action = await this.orm.call("nc.mail.message", "nc_open_composer", [[id]]);
        await this.action.doAction(action);
    }

    async compose() {
        const action = await this.orm.call("nc.mail.message", "nc_compose", [], {
            mailbox_id: this.state.mailboxId || false,
        });
        await this.action.doAction(action);
    }

    async replyAction(method, id) {
        const action = await this.orm.call("nc.mail.message", method, [[id]]);
        await this.action.doAction(action);
    }

    async syncNow() {
        const boxes = this.state.mailboxId ? [this.state.mailboxId]
            : this.state.mailboxes.filter((b) => b.state !== "not_connected").map((b) => b.id);
        if (!boxes.length) {
            this.notification.add(_t("No connected mailbox to synchronise."), { type: "warning" });
            return;
        }
        await this.orm.call("nc.mail.mailbox", "action_sync_now", [boxes]);
        await this.refresh();
    }

    async joinMailbox(box) {
        await this.orm.call("nc.mail.mailbox", "nc_join", [[box.id]]);
        await this.loadState();
    }

    openMailboxes() {
        return this.action.doAction("ncollection_mail_workspace.action_nc_mail_mailboxes");
    }

    openContact(partner) {
        return this.action.doAction({ type: "ir.actions.act_window", res_model: "res.partner",
            res_id: partner.id, views: [[false, "form"]], target: "current" });
    }

    attachmentUrl(att) {
        return `/web/content/${att.id}?download=true`;
    }

    shortDate(value) {
        if (!value) {
            return "";
        }
        const d = new Date(value.replace(" ", "T") + "Z");
        const now = new Date();
        return d.toDateString() === now.toDateString()
            ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
            : d.toLocaleDateString();
    }

    longDate(value) {
        return value ? new Date(value.replace(" ", "T") + "Z").toLocaleString() : "";
    }
}

registry.category("actions").add("nc_mail_workspace", NcMailWorkspace);
