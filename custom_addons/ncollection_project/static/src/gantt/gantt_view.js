/** @odoo-module **/
import { Component, onWillUnmount, useEffect, useRef, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { localization } from "@web/core/l10n/localization";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useBus, useService } from "@web/core/utils/hooks";
import { useSetupAction } from "@web/search/action_hook";
import { CogMenu } from "@web/search/cog_menu/cog_menu";
import { Layout } from "@web/search/layout";
import { SearchBar } from "@web/search/search_bar/search_bar";
import { useSearchBarToggler } from "@web/search/search_bar/search_bar_toggler";
import { useModel } from "@web/model/model";
import { FormViewDialog } from "@web/views/view_dialogs/form_view_dialog";
import { standardViewProps } from "@web/views/standard_view_props";
import { GanttModel, SCALES } from "./gantt_model";

const { DateTime } = luxon;
const MOVED = 4;              // pixels before a press becomes a drag
const WORKDAY = 8;            // hours of one planned day when a task is first put on the schedule

export class GanttArchParser {
    parse(arch) {
        const get = (name) => arch.getAttribute(name) || "";
        const flag = (name) => !["0", "false", "False"].includes(get(name));
        const info = {
            dateStart: get("date_start"),
            dateStop: get("date_stop"),
            groupBy: get("default_group_by"),
            color: get("color"),
            progress: get("progress"),
            hours: get("hours"),
            done: get("done"),
            scale: get("default_scale") in SCALES ? get("default_scale") : "month",
            canCreate: flag("create"),
            canEdit: flag("edit"),
        };
        const named = [...arch.querySelectorAll("field")].map((node) => node.getAttribute("name"));
        info.fieldNames = [...new Set([...named, info.dateStart, info.dateStop, info.color, info.progress, info.hours,
                                       info.done].filter(Boolean))];
        return info;
    }
}

export class GanttController extends Component {
    static template = "ncollection_project.GanttView";
    static components = { Layout, SearchBar, CogMenu };
    static props = { ...standardViewProps, archInfo: Object };

    setup() {
        this.dialog = useService("dialog");
        this.model = useModel(GanttModel, {
            archInfo: this.props.archInfo, resModel: this.props.resModel, fields: this.props.fields,
            state: this.props.state,
        });
        useBus(this.model.bus, "update", () => this.render());
        this.searchBarToggler = useSearchBarToggler();
        this.grid = useRef("grid");
        this.state = useState({ panel: !this.env.isSmall, drag: null });
        this.scales = Object.entries(SCALES).map(([key, s]) => ({ key, label: s.label }));
        useSetupAction({ getLocalState: () => this.model.exportedState });
        this.onMove = this.onMove.bind(this);
        this.onUp = this.onUp.bind(this);
        this.onKey = (ev) => ev.key === "Escape" && this.stopDrag();
        onWillUnmount(() => this.stopDrag());
        // a period wider than the screen opens on today
        useEffect(() => {
            const line = this.grid.el?.querySelector(".o_nc_gantt__now > i");
            line?.scrollIntoView({ inline: "center", block: "nearest" });
        }, () => [this.model.scale, this.model.date.toISODate(), Boolean(this.model.rows.length)]);
    }

    get locale() {
        return String(user.lang || "en").startsWith("ar") ? { locale: "ar-u-nu-latn" } : {};
    }

    // ------------------------------------------------------------ the period
    get title() {
        const { start, end } = this.model.range;
        const text = (d, f) => d.toFormat(f, this.locale);
        return {
            day: () => text(start, "d LLLL yyyy"),
            week: () => `${text(start, "d LLL")} – ${text(end, "d LLL yyyy")}`,
            month: () => text(start, "LLLL yyyy"),
            year: () => text(start, "yyyy"),
        }[this.model.scale]();
    }

    get cells() {
        const now = DateTime.local();
        const scale = this.model.scale;
        return this.model.cells.map((c) => ({
            key: c.start.toISO(),
            start: c.start,
            label: c.start.toFormat({ day: "HH", week: "ccc", month: "ccccc", year: "LLL" }[scale], this.locale),
            number: ["week", "month"].includes(scale) ? c.start.toFormat("d", this.locale) : "",
            off: scale !== "year" && scale !== "day" && localization.weekStart !== undefined && this.isWeekend(c.start),
            now: now >= c.start && now < c.end,
        }));
    }

    /** Saturday and Sunday; Friday and Saturday where the week starts on Sunday or Saturday in an Arabic interface. */
    isWeekend(date) {
        const gulf = Boolean(this.locale.locale) && localization.weekStart !== 1;
        return (gulf ? [5, 6] : [6, 7]).includes(date.weekday);
    }

    get nowPosition() {
        const { start, end } = this.model.range;
        const now = DateTime.local();
        return now < start || now > end ? null : ((now - start) / (end - start)) * 100;
    }

    step(n) {
        const { date, scale } = this.model;
        return this.model.load({ date: date.plus({ [scale + "s"]: n }) });
    }

    today() {
        return this.model.load({ date: DateTime.local() });
    }

    setScale(scale) {
        return this.model.load({ scale });
    }

    hours(value) {
        const minutes = Math.round((value || 0) * 60);
        return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
    }

    tooltip(item) {
        const day = (d) => d.toFormat("d LLL HH:mm", this.locale);
        const lines = [item.name];
        if (item.colorName) {
            lines.push(item.colorName);
        }
        if (item.stop) {
            lines.push(item.planned ? `${day(item.start)} – ${day(item.stop)}` : _t("Due %s", day(item.stop)));
        }
        if (item.hours) {
            lines.push(_t("%s hours planned", this.hours(item.hours)));
        }
        return lines.join("\n");
    }

    // ------------------------------------------------------------ records
    openItem(item) {
        this.dialog.add(FormViewDialog, {
            resModel: this.props.resModel, resId: item.id, title: item.name, context: this.props.context,
            onRecordSaved: () => this.model.load({}),
        });
    }

    create(defaults = {}) {
        this.dialog.add(FormViewDialog, {
            resModel: this.props.resModel, title: _t("New"),
            context: { ...this.props.context, ...defaults },
            onRecordSaved: () => this.model.load({}),
        });
    }

    onCellClick(ev, row) {
        if (this.justDragged || !this.props.archInfo.canCreate || ev.target.closest(".o_nc_gantt__bar")) {
            return;
        }
        const { dateStart, dateStop } = this.props.archInfo;
        const start = this.dateAt(ev.clientX);
        const defaults = {
            ["default_" + dateStart]: this.model.serialize(dateStart, this.dayStart(start)),
            ["default_" + dateStop]: this.model.serialize(dateStop, this.dayStart(start).plus({ hours: WORKDAY })),
        };
        if (row.key) {
            const field = this.props.fields[this.model.groupField];
            defaults["default_" + this.model.groupField] = field.type === "many2many" ? [[6, 0, [row.key]]] : row.key;
        }
        this.create(defaults);
    }

    // ------------------------------------------------------------ drag and drop
    get ltr() {
        return localization.direction !== "rtl";
    }

    /** Where the dragged card is drawn, counted from the side the page starts on. */
    get ghostStart() {
        const { x } = this.state.drag;
        return this.ltr ? x : document.documentElement.clientWidth - x;
    }

    /** The moment under a horizontal position on the screen. */
    dateAt(x) {
        const box = this.grid.el.querySelector(".o_nc_gantt__head-cells").getBoundingClientRect();
        const share = (this.ltr ? x - box.left : box.right - x) / box.width;
        const { start, end } = this.model.range;
        const snap = SCALES[this.model.scale].snap;
        return start.plus({ milliseconds: Math.min(0.9999, Math.max(0, share)) * (end - start) }).startOf(snap);
    }

    dayStart(date) {
        return this.model.scale === "day" ? date : date.set({ hour: 9 });
    }

    startDrag(ev, item, row, mode) {
        // A finger scrolls; it opens the task with a tap, and the form changes its dates.
        if (ev.button || ev.pointerType === "touch" || !this.props.archInfo.canEdit) {
            return;
        }
        ev.stopPropagation();
        this.drag = { item, row, mode, x: ev.clientX, y: ev.clientY, from: this.dateAt(ev.clientX), moved: false };
        window.addEventListener("pointermove", this.onMove);
        window.addEventListener("pointerup", this.onUp);
        window.addEventListener("keydown", this.onKey);
    }

    onMove(ev) {
        const drag = this.drag;
        if (!drag.moved && Math.hypot(ev.clientX - drag.x, ev.clientY - drag.y) < MOVED) {
            return;
        }
        drag.moved = true;
        const target = document.elementFromPoint(ev.clientX, ev.clientY)?.closest("[data-nc-row]");
        drag.target = target ? this.model.rows[Number(target.dataset.ncRow)] : null;
        const next = this.nextDates(this.dateAt(ev.clientX));
        this.state.drag = {
            id: drag.item.id, x: ev.clientX, y: ev.clientY, name: drag.item.name,
            row: drag.target ? drag.target.key : undefined, inside: Boolean(drag.target),
            when: next && `${next.start.toFormat("d LLL HH:mm", this.locale)} – ${next.stop.toFormat("d LLL HH:mm", this.locale)}`,
        };
    }

    nextDates(at) {
        const { item, mode, from } = this.drag;
        if (mode === "new") {
            const start = this.dayStart(at);
            const days = Math.max(1, Math.ceil(item.hours / WORKDAY));
            return { start, stop: start.plus({ days: days - 1, hours: Math.min(WORKDAY, item.hours || WORKDAY) }) };
        }
        const unit = SCALES[this.model.scale].snap + "s";
        const delta = Math.round(at.diff(from, unit)[unit]);
        let { start, stop } = item;
        if (mode !== "end") {
            start = start.plus({ [unit]: delta });
        }
        if (mode !== "start") {
            stop = stop.plus({ [unit]: delta });
        }
        return start < stop ? { start, stop } : null;
    }

    async onUp(ev) {
        const drag = this.drag;
        const next = drag.moved && this.nextDates(this.dateAt(ev.clientX));
        const target = drag.target;
        this.stopDrag();
        if (!drag.moved) {
            return;
        }
        // the click that ends a drag opens nothing
        this.justDragged = true;
        setTimeout(() => (this.justDragged = false), 0);
        if (!next || (!target && drag.mode !== "start" && drag.mode !== "end")) {
            return;
        }
        const resizing = drag.mode === "start" || drag.mode === "end";
        const from = drag.row ? drag.row.key : undefined;
        const to = resizing || !target ? from : target.key;
        const same = from === to && +next.start === +drag.item.start && +next.stop === +drag.item.stop;
        if (!same) {
            await this.model.schedule(drag.item, { ...next, from: from || false, to: to === undefined ? undefined : to });
        }
    }

    stopDrag() {
        window.removeEventListener("pointermove", this.onMove);
        window.removeEventListener("pointerup", this.onUp);
        window.removeEventListener("keydown", this.onKey);
        this.drag = null;
        if (this.state.drag) {
            this.state.drag = null;
        }
    }

    onBarClick(item) {
        if (!this.justDragged) {
            this.openItem(item);
        }
    }
}

export const ganttView = {
    type: "nc_gantt",
    display_name: _t("Gantt"),
    icon: "fa fa-tasks",
    multiRecord: true,
    Controller: GanttController,
    ArchParser: GanttArchParser,
    searchMenuTypes: ["filter", "groupBy", "favorite"],
    props: (props, view) => ({ ...props, archInfo: new view.ArchParser().parse(props.arch) }),
};

registry.category("views").add("nc_gantt", ganttView);
