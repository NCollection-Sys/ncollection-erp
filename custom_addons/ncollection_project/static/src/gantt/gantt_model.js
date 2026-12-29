/** @odoo-module **/
/*
 * What the schedule shows: the records inside the visible period, one row per value of the group (a person, a project,
 * a stage ...), and the open records that have no dates yet. Everything is read and written as the user, through the
 * ORM: a drag is an ordinary write, refused by the same rules as the form.
 */
import { _t } from "@web/core/l10n/translation";
import {
    deserializeDate,
    deserializeDateTime,
    serializeDate,
    serializeDateTime,
} from "@web/core/l10n/dates";
import { KeepLast } from "@web/core/utils/concurrency";
import { Model } from "@web/model/model";

const { DateTime, Interval } = luxon;

export const SCALES = {
    day: { label: _t("Day"), unit: "hour", snap: "hour" },
    week: { label: _t("Week"), unit: "day", snap: "day" },
    month: { label: _t("Month"), unit: "day", snap: "day" },
    year: { label: _t("Year"), unit: "month", snap: "day" },
};
const LIMIT = 500;
const PANEL_LIMIT = 80;
const COLORS = 8;

export class GanttModel extends Model {
    setup(params) {
        this.archInfo = params.archInfo;
        this.resModel = params.resModel;
        this.fields = params.fields;
        this.scale = params.state?.scale || params.archInfo.scale;
        this.date = params.state?.date ? DateTime.fromISO(params.state.date) : DateTime.local();
        this.keepLast = new KeepLast();
        this.rows = [];
        this.toSchedule = [];
        this.more = 0;
    }

    get exportedState() {
        return { scale: this.scale, date: this.date.toISODate() };
    }

    get range() {
        return { start: this.date.startOf(this.scale), end: this.date.endOf(this.scale) };
    }

    get cells() {
        const { start, end } = this.range;
        const unit = SCALES[this.scale].unit;
        return Interval.fromDateTimes(start, end.plus({ millisecond: 1 }))
            .splitBy({ [unit + "s"]: 1 })
            .map((i) => ({ start: i.start, end: i.end }));
    }

    async load(params = {}) {
        if (params.domain) {
            this.domain = params.domain;
            this.context = params.context;
            const chosen = (params.groupBy || [])[0];
            this.groupField = chosen ? chosen.split(":")[0] : this.archInfo.groupBy;
        }
        if (params.scale) {
            this.scale = params.scale;
        }
        if (params.date) {
            this.date = params.date;
        }
        const { dateStart, dateStop, done } = this.archInfo;
        const { start, end } = this.range;
        const specification = this.specification;
        const shown = [
            "&", "&", [dateStop, ">=", this.serialize(dateStop, start)], [dateStop, "!=", false],
            "|", [dateStart, "<=", this.serialize(dateStart, end)],
            "&", [dateStart, "=", false], [dateStop, "<=", this.serialize(dateStop, end)],
        ];
        const waiting = ["|", [dateStart, "=", false], [dateStop, "=", false]];
        if (done) {
            waiting.unshift("&", [done, "=", false]);
        }
        const read = (domain, limit) =>
            this.orm.webSearchRead(this.resModel, domain, {
                specification, limit, order: `${dateStop}, id`, context: this.context,
            });
        const both = (a, b) => (a.length ? ["&", ...this.normalize(a), ...b] : b);
        const [visible, open] = await this.keepLast.add(
            Promise.all([read(both(this.domain, shown), LIMIT), read(both(this.domain, waiting), PANEL_LIMIT)])
        );
        this.more = Math.max(0, visible.length - visible.records.length);
        this.toSchedule = open.records.map((r) => this.toItem(r));
        this.toScheduleCount = open.length;
        this.rows = this.buildRows(visible.records.map((r) => this.toItem(r)));
        this.notify();
    }

    /** An implicit "and" between the terms of a domain, written out so that another one can be put before it. */
    normalize(domain) {
        let expected = 1;
        const out = [];
        for (const term of domain) {
            if (expected === 0) {
                out.unshift("&");
                expected = 1;
            }
            out.push(term);
            if (term === "&" || term === "|") {
                expected++;
            } else if (term !== "!") {
                expected--;
            }
        }
        return out;
    }

    get specification() {
        const names = new Set([...this.archInfo.fieldNames, this.groupField]);
        const spec = { display_name: {} };
        for (const name of names) {
            const field = this.fields[name];
            if (field) {
                spec[name] = ["many2one", "many2many", "one2many"].includes(field.type)
                    ? { fields: { display_name: {} } } : {};
            }
        }
        return spec;
    }

    serialize(name, date) {
        return this.fields[name].type === "date" ? serializeDate(date) : serializeDateTime(date);
    }

    deserialize(name, value) {
        if (!value) {
            return null;
        }
        return this.fields[name].type === "date" ? deserializeDate(value) : deserializeDateTime(value);
    }

    toItem(record) {
        const { dateStart, dateStop, color, progress, hours, done } = this.archInfo;
        const stop = this.deserialize(dateStop, record[dateStop]);
        // only a deadline: the task is shown on the day it is due
        const start = this.deserialize(dateStart, record[dateStart]) || (stop && stop.startOf("day"));
        const tone = record[color];
        return {
            id: record.id,
            name: record.display_name,
            record,
            start: start && stop && start > stop ? stop : start,
            stop,
            planned: Boolean(record[dateStart] && record[dateStop]),
            color: (tone ? tone.id || Number(tone) || 0 : 0) % COLORS,
            colorName: tone && tone.display_name,
            progress: Math.min(1, Math.max(0, record[progress] || 0)),
            hours: record[hours] || 0,
            done: Boolean(record[done]),
            late: Boolean(stop && !record[done] && stop < DateTime.local()),
        };
    }

    /** The values a record has in the grouped field: [[key, label], ...]; a task with two people is in two rows. */
    groupsOf(record) {
        const field = this.fields[this.groupField];
        const value = record[this.groupField];
        if (Array.isArray(value)) {
            return value.length ? value.map((v) => [v.id, v.display_name]) : [[false, this.emptyLabel]];
        }
        if (value && typeof value === "object") {
            return [[value.id, value.display_name]];
        }
        if (field.type === "selection") {
            const option = field.selection.find((o) => o[0] === value);
            return [[value, option ? option[1] : this.emptyLabel]];
        }
        return [[value || false, value ? String(value) : this.emptyLabel]];
    }

    get emptyLabel() {
        return this.groupField === "user_ids" ? _t("Unassigned") : _t("None");
    }

    buildRows(items) {
        const rows = new Map();
        for (const item of items) {
            const groups = this.groupsOf(item.record);
            for (const [key, label] of groups) {
                if (!rows.has(key)) {
                    rows.set(key, { key, label, items: [], hours: 0 });
                }
                const row = rows.get(key);
                row.items.push({ ...item, key: `${key}_${item.id}` });
                row.hours += item.hours / groups.length;     // shared work is shared, so the rows add up
            }
        }
        const out = [...rows.values()].sort(
            (a, b) => (a.key === false) - (b.key === false) || String(a.label).localeCompare(String(b.label))
        );
        for (const row of out) {
            this.stack(row);
        }
        return out;
    }

    /** Give each bar of a row a lane, so that bars of the same days lie under each other. */
    stack(row) {
        const { start, end } = this.range;
        const span = end - start;
        const unit = this.scale === "day" ? "hour" : "day";
        const lanes = [];
        row.items.sort((a, b) => a.start - b.start || a.id - b.id);
        for (const item of row.items) {
            const from = Math.max(item.start.startOf(unit), start);
            const to = Math.min(item.stop.endOf(unit), end);
            item.left = ((from - start) / span) * 100;
            item.width = Math.max(((to - from) / span) * 100, 0.6);
            let lane = lanes.findIndex((until) => until <= from);
            if (lane < 0) {
                lane = lanes.length;
            }
            lanes[lane] = to;
            item.lane = lane;
            item.cutStart = item.start < start;
            item.cutEnd = item.stop > end;
        }
        row.lanes = Math.max(lanes.length, 1);
    }

    // ------------------------------------------------------------ changes
    async schedule(item, { start, stop, from, to }) {
        const { dateStart, dateStop } = this.archInfo;
        const vals = {};
        if (start) {
            vals[dateStart] = this.serialize(dateStart, start);
        }
        if (stop) {
            vals[dateStop] = this.serialize(dateStop, stop);
        }
        if (to !== undefined && to !== from) {
            const field = this.fields[this.groupField];
            if (field.type === "many2many") {
                vals[this.groupField] = [...(from ? [[3, from]] : []), ...(to ? [[4, to]] : [])];
            } else {
                vals[this.groupField] = to;
            }
        }
        try {
            await this.orm.write(this.resModel, [item.id], vals, { context: this.context });
        } finally {
            await this.load({});          // refused or not, the screen shows what is stored
        }
    }
}
