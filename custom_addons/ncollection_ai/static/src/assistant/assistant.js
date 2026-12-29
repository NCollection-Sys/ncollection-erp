/** @odoo-module **/
import { Component, onWillStart, onWillUnmount, useEffect, useExternalListener, useRef, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { localization } from "@web/core/l10n/localization";
import { deserializeDateTime } from "@web/core/l10n/dates";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useBus, useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { renderMarkdownSubset } from "./markdown";

const MAX_FILE = 8 * 1024 * 1024;

export class NcAiButton extends Component {
    static template = "ncollection_ai.Button";
    static props = {};

    setup() {
        this.ai = useService("nc_ai");
        this.state = useState(this.ai.state);
        useExternalListener(browser, "keydown", (ev) => {
            if (ev.altKey && ev.shiftKey && ev.code === "KeyI" && this.state.enabled) {
                ev.preventDefault();
                this.ai.toggle();
            }
        });
    }
    get title() {
        return this.state.open ? _t("Close the assistant") : _t("Ask the assistant (Alt+Shift+I)");
    }
}

const FLOAT_KEY = "nc_ai_float";
const FLOAT_EDGE = 8;

/** The round button at the bottom of the page. It can be dragged out of the way; this browser remembers where. */
export class NcAiFloat extends Component {
    static template = "ncollection_ai.Float";
    static props = {};

    setup() {
        this.ai = useService("nc_ai");
        this.state = useState(this.ai.state);
        this.place = useState({ end: null, bottom: null });
        this.drag = null;
        this.moved = false;
        try {
            const saved = JSON.parse(browser.localStorage.getItem(FLOAT_KEY));
            if (saved && Number.isFinite(saved.end) && Number.isFinite(saved.bottom)) {
                Object.assign(this.place, saved);
            }
        } catch {
            // an unreadable place is no place: the button stays in its corner
        }
        useExternalListener(browser, "resize", () => this.place.end !== null && this.moveTo(this.place.end, this.place.bottom));
    }
    get title() {
        return _t("Ask the assistant (Alt+Shift+I)");
    }
    get style() {
        return this.place.end === null ? "" : `inset-inline-end: ${this.place.end}px; inset-block-end: ${this.place.bottom}px;`;
    }
    moveTo(end, bottom, size = 52) {
        const clamp = (value, max) => Math.round(Math.min(Math.max(value, FLOAT_EDGE), Math.max(max - size - FLOAT_EDGE, FLOAT_EDGE)));
        this.place.end = clamp(end, browser.innerWidth);
        this.place.bottom = clamp(bottom, browser.innerHeight);
    }
    onPointerDown(ev) {
        if (ev.button) {
            return;
        }
        const box = ev.currentTarget.getBoundingClientRect();
        const rtl = localization.direction === "rtl";
        this.moved = false;
        this.drag = { x: ev.clientX, y: ev.clientY, rtl, size: box.width,
                      end: rtl ? box.left : browser.innerWidth - box.right, bottom: browser.innerHeight - box.bottom };
        ev.currentTarget.setPointerCapture(ev.pointerId);
    }
    onPointerMove(ev) {
        if (!this.drag) {
            return;
        }
        const dx = ev.clientX - this.drag.x;
        const dy = ev.clientY - this.drag.y;
        if (this.moved || Math.hypot(dx, dy) > 6) {
            this.moved = true;
            this.moveTo(this.drag.end + (this.drag.rtl ? dx : -dx), this.drag.bottom - dy, this.drag.size);
        }
    }
    onPointerUp() {
        if (this.drag && this.moved) {
            browser.localStorage.setItem(FLOAT_KEY, JSON.stringify({ end: this.place.end, bottom: this.place.bottom }));
        }
        this.drag = null;
    }
    onClick() {
        // the click that ends a drag is not a question
        if (!this.moved) {
            this.ai.toggle();
        }
        this.moved = false;
    }
}

export class NcAiPanel extends Component {
    static template = "ncollection_ai.Panel";
    static components = { Dropdown, DropdownItem };
    static props = {};

    setup() {
        this.ai = useService("nc_ai");
        this.action = useService("action");
        this.dialog = useService("dialog");
        this.state = useState(this.ai.state);
        this.local = useState({ text: "", files: [], list: false, search: "", renaming: false, listening: false,
                                notice: "", copied: false, where: null });
        this.messages = useRef("messages");
        this.input = useRef("input");
        this.file = useRef("file");
        this.canListen = Boolean(browser.SpeechRecognition || browser.webkitSpeechRecognition);
        useBus(this.env.bus, "ACTION_MANAGER:UI-UPDATED", () =>
            browser.setTimeout(() => {
                const where = this.ai.lookingAt();
                // Only a changed place costs a request.
                if (this.state.open && JSON.stringify(where) !== JSON.stringify(this.local.where)) {
                    this.local.where = where;
                    this.ai.refresh().catch(() => {});
                }
            }, 0)
        );
        useEffect(
            (open) => {
                document.body.classList.toggle("nc-ai-open", Boolean(open && !this.state.page));
                if (open) {
                    this.local.where = this.ai.lookingAt();
                    this.input.el?.focus({ preventScroll: true });
                }
            },
            () => [this.isShown && this.state.enabled]
        );
        useEffect(
            () => {
                const el = this.messages.el;
                if (el) {
                    el.scrollTop = el.scrollHeight;
                }
            },
            () => [this.state.messages.length, this.state.busy, this.state.error, this.state.open, this.local.list]
        );
        onWillUnmount(() => document.body.classList.remove("nc-ai-open"));
    }

    get isShown() {
        return this.state.open && !this.state.page;
    }
    hour(message) {
        return deserializeDateTime(message.create_date).toLocaleString({ hour: "numeric", minute: "2-digit" });
    }
    // Tool results are the workspace's own traffic, not part of the talk.
    get shown() {
        return this.state.messages.filter(
            (m) => m.kind === "message" && (m.role === "user" || m.body !== "-" || m.cards.length || this.state.showSteps)
        );
    }
    get agent() {
        return this.state.agents.find((a) => a.id === this.state.agentId);
    }
    get titleList() {
        return _t("Conversations");
    }
    get titleNew() {
        return _t("Assistant");
    }
    render_(message) {
        return renderMarkdownSubset(message.body);
    }
    cardTitle(card) {
        if (card.kind === "create") {
            return _t("Create: %s", card.title);
        }
        return card.count > 1 ? _t("Change %(count)s records: %(kind)s", { count: card.count, kind: card.title })
            : _t("Change: %s", card.title);
    }

    async submit() {
        const text = this.local.text.trim();
        if (!text || this.state.busy) {
            return;
        }
        const files = this.local.files.map(({ name, data }) => ({ name, data }));
        const kept = { text: this.local.text, files: this.local.files };
        Object.assign(this.local, { text: "", files: [], notice: "" });
        // Written directly too: Enter right after the last letter comes before the field was drawn with that letter.
        this.input.el.value = "";
        this.grow();
        if (!(await this.ai.ask({ text, files }))) {
            // A refusal is normal (a password in the text, a busy server): give the question back.
            Object.assign(this.local, kept);
        }
    }
    onKeydown(ev) {
        if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) {
            ev.preventDefault();
            this.submit();
        }
    }
    onPanelKeydown(ev) {
        if (ev.key === "Escape") {
            ev.stopPropagation();
            this.ai.toggle(false);
        }
    }
    grow() {
        const el = this.input.el;
        if (el) {
            el.style.height = "auto";
            el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
        }
    }
    suggest(item) {
        this.ai.ask(item.key ? { key: item.key } : { text: item.text, agent_id: item.agent_id });
    }

    // ---- files
    async addFiles(list) {
        this.local.notice = "";
        for (const file of [...list].slice(0, 5 - this.local.files.length)) {
            if (file.size > MAX_FILE) {
                this.local.notice = _t("%s is larger than 8 MB.", file.name);
                continue;
            }
            const url = await new Promise((resolve, reject) => {
                const reader = new FileReader();
                reader.onload = () => resolve(reader.result);
                reader.onerror = reject;
                reader.readAsDataURL(file);
            });
            this.local.files.push({ name: file.name, data: url.split(",")[1] || "",
                                    raw: file.type.startsWith("image/") });
        }
        if (this.file.el) {
            this.file.el.value = "";
        }
    }
    onPaste(ev) {
        if (ev.clipboardData?.files.length) {
            ev.preventDefault();
            this.addFiles(ev.clipboardData.files);
        }
    }

    // ---- voice: the browser's own recognition; nothing is sent until the person sends the text
    listen() {
        if (this.recognition) {
            this.recognition.stop();
            return;
        }
        const Recognition = browser.SpeechRecognition || browser.webkitSpeechRecognition;
        const recognition = new Recognition();
        recognition.lang = user.lang;
        recognition.interimResults = false;
        recognition.onresult = (ev) => {
            const said = [...ev.results].map((r) => r[0].transcript).join(" ");
            this.local.text = `${this.local.text} ${said}`.trim();
        };
        recognition.onerror = () => {
            this.local.notice = _t("The microphone could not be used.");
        };
        recognition.onend = () => {
            this.recognition = null;
            this.local.listening = false;
        };
        this.recognition = recognition;
        this.local.listening = true;
        recognition.start();
    }

    // ---- conversations
    async showList() {
        this.local.list = !this.local.list;
        if (this.local.list) {
            await this.ai.search("");
        }
    }
    fullPage() {
        this.action.doAction("ncollection_ai.action_ai_home");
    }
    async openConversation(id) {
        await this.ai.load(id);
        this.local.list = false;
    }
    async rename(conversation, ev) {
        const name = ev.target.value.trim();
        this.local.renaming = false;
        if (name && name !== conversation.name) {
            await this.ai.rename(conversation.id, name);
        }
    }
    askRemove(conversation) {
        this.dialog.add(ConfirmationDialog, {
            title: _t("Delete this conversation?"),
            body: _t("The conversation and the files attached to it are deleted for good."),
            confirmLabel: _t("Delete"),
            confirm: () => this.ai.remove(conversation.id),
            cancel: () => {},
        });
    }

    // ---- answers
    async copy(message) {
        await browser.navigator.clipboard.writeText(message.body);
        this.local.copied = message.id;
        browser.setTimeout(() => (this.local.copied = false), 1500);
    }
    openCard(card) {
        this.state.open = !this.env.isSmall;
        this.action.doAction({
            type: "ir.actions.act_window", res_model: card.model, target: "current", name: card.title,
            ...(card.ids.length === 1 ? { res_id: card.ids[0], views: [[false, "form"]] }
                : { views: [[false, "list"], [false, "form"]], domain: [["id", "in", card.ids]] }),
        });
    }
}

/** The application: the same talk as the panel, on a page of its own. */
export class NcAiPage extends NcAiPanel {
    static template = "ncollection_ai.Page";
    static props = { ...standardActionServiceProps };

    setup() {
        super.setup();
        this.local.ready = false;
        this.state.page = true;
        this.state.open = false;
        onWillStart(() => {
            this.env.config.setDisplayName("AI");
            // Not awaited: the page opens at once, and says so when the service does not answer.
            this.ai.refresh().catch(() => {}).then(() => { this.local.ready = true; });
        });
        onWillUnmount(() => { this.state.page = false; });
    }
    get isShown() {
        return this.local.ready;
    }
    onPanelKeydown() {}
    startNew() {
        this.ai.fresh();
        this.local.list = false;
        this.input.el?.focus();
    }
}

registry.category("actions").add("ncollection_ai.home", NcAiPage);
registry.category("systray").add("ncollection_ai.button", { Component: NcAiButton }, { sequence: 21 });
registry.category("main_components").add("NcAiFloat", { Component: NcAiFloat });
registry.category("main_components").add("NcAiPanel", { Component: NcAiPanel });
