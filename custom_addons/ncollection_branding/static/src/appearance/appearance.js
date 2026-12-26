/** @odoo-module **/
import { Component, useEffect, useRef } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";
import { DEFAULT_ACCENT, DEFAULT_BUTTONS, accentOf, applyLook, isColour } from "./look";

// What each look does when an option is left to it: only to show the user which choice is on.
const LOOK_DEFAULTS = {
    navy: { nc_bar_height: "normal", nc_bar_shape: "square", nc_bar_marker: "underline", nc_bar_menu: "joined" },
    white: { nc_bar_height: "normal", nc_bar_shape: "rounded", nc_bar_marker: "pill", nc_bar_menu: "floating" },
    card: { nc_bar_height: "normal", nc_bar_shape: "pill", nc_bar_marker: "pill", nc_bar_menu: "floating" },
};
const NO_OPTIONS = { nc_bar_height: false, nc_bar_shape: false, nc_bar_marker: false, nc_bar_menu: false };
const SWATCHES = ["#0F766E", "#1F7A4D", "#0E7490", "#2563EB", "#4338CA", "#6B3FA0", "#9D174D", "#7A1F3D", "#B45309", "#334155"];

/**
 * Company > Appearance: the look of the top bar and the system's colours, with a live preview.
 *
 * It only edits the record's fields, so Save, Discard and who may change what stay the form's and the server's. The
 * preview is drawn by the stylesheet of the real bar (see look.js), not by a copy of it. After a save the open page
 * takes the new look at once; the other users get it on their next page load.
 */
export class NcAppearance extends Component {
    static template = "ncollection_branding.Appearance";
    static props = { ...standardWidgetProps };

    setup() {
        this.preview = useRef("preview");
        this.picker = useRef("picker");
        useEffect(() => {
            applyLook(this.preview.el, this.data, { nested: true });
            for (const el of this.picker.el.querySelectorAll("[data-look]")) {
                applyLook(el, { ...this.data, ...NO_OPTIONS, nc_bar_style: el.dataset.look }, { nested: true });
            }
        });
        // dirty -> clean is a save or a discard: either way the record now holds what is stored
        this.wasDirty = this.props.record.dirty;
        useEffect(
            (dirty) => {
                if (this.wasDirty && !dirty && this.props.record.resId === user.activeCompany?.id) {
                    applyLook(document.documentElement, this.data);
                    // the bar may be narrower now: Odoo then decides again which menus go under "More"
                    window.dispatchEvent(new Event("resize"));
                }
                this.wasDirty = dirty;
            },
            () => [this.props.record.dirty]
        );
    }

    get data() {
        return this.props.record.data;
    }

    get style() {
        return this.data.nc_bar_style || "navy";
    }

    get styles() {
        return [
            { value: "white", label: _t("Clean white"), hint: _t("A white bar with a line of your colour") },
            { value: "card", label: _t("Floating card"), hint: _t("A rounded bar with a gradient of your colour") },
            { value: "navy", label: _t("Dark navy"), hint: _t("A dark bar, the usual one") },
        ];
    }

    get options() {
        const group = (name, label, choices) => ({
            name,
            label,
            current: this.data[name] || LOOK_DEFAULTS[this.style][name],
            choices: choices.map(([value, text]) => ({ value, text })),
        });
        return [
            group("nc_bar_height", _t("Bar height"), [["compact", _t("Compact")], ["normal", _t("Normal")], ["tall", _t("Tall")]]),
            group("nc_bar_shape", _t("Item shape"), [["square", _t("Square")], ["rounded", _t("Rounded")], ["pill", _t("Pill")]]),
            group("nc_bar_marker", _t("Open item"), [["underline", _t("Underline")], ["pill", _t("Filled")]]),
            group("nc_bar_menu", _t("Menus"), [["joined", _t("Joined to the bar")], ["floating", _t("Floating")]]),
        ];
    }

    get accent() {
        return accentOf(this.data);
    }

    get swatches() {
        return SWATCHES;
    }

    get usesSystemAccent() {
        const own = this.data.nc_primary_color;
        return !isColour(own) || own.toUpperCase() === DEFAULT_ACCENT;
    }

    /** The optional colours: each is empty until the user gives it one, and shows where it comes from meanwhile. */
    get colours() {
        return [
            { name: "nc_bar_background", label: _t("Top bar colour"), empty: _t("From the accent colour") },
            { name: "nc_secondary_color", label: _t("Buttons and links"), empty: _t("From the accent colour") },
            { name: "nc_page_color", label: _t("Page background"), empty: _t("As the chosen look has it"),
              note: _t("Painted as a light tint, so the text stays easy to read.") },
        ];
    }

    update(values) {
        if (!this.props.readonly) {
            this.props.record.update(values);
        }
    }

    /** Another look starts from its own options, so each one is first seen as it was designed. */
    chooseStyle(value) {
        if (value !== this.style) {
            this.update({ nc_bar_style: value, ...NO_OPTIONS });
        }
    }

    chooseOption(name, value) {
        this.update({ [name]: value === LOOK_DEFAULTS[this.style][name] ? false : value });
    }

    setAccent(value) {
        const values = { nc_primary_color: value };
        // buttons still on the colour every company is created with were never chosen: they go with the accent
        if ((this.data.nc_secondary_color || "").toUpperCase() === DEFAULT_BUTTONS) {
            values.nc_secondary_color = false;
        }
        this.update(values);
    }

    setColour(name, value) {
        if (name === "nc_primary_color") {
            this.setAccent(value);
        } else {
            this.update({ [name]: value });
        }
    }

    /** A typed value counts only when it is a full colour; otherwise the box goes back to what is set. */
    onTyped(name, ev) {
        let value = ev.target.value.trim();
        if (value && !value.startsWith("#")) {
            value = `#${value}`;
        }
        if (isColour(value)) {
            this.setColour(name, value.toUpperCase());
        } else {
            ev.target.value = name === "nc_primary_color" ? this.accent : this.data[name] || "";
        }
    }

    reset() {
        this.update({
            ...NO_OPTIONS,
            nc_bar_style: "navy",
            nc_primary_color: DEFAULT_ACCENT,
            nc_secondary_color: DEFAULT_BUTTONS,
            nc_bar_background: false,
            nc_page_color: false,
            nc_accent_surfaces: false,
        });
    }
}

registry.category("view_widgets").add("nc_appearance", { component: NcAppearance });
