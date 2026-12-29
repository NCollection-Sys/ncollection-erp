/** @odoo-module **/
// The look of the web client from a company's values: the same attributes and custom properties the server writes on
// <html> (res.company._nc_look_attributes). Applied to the preview while editing, and to the page itself after a save.

const HEX = /^#[0-9a-f]{6}$/i;
// the value every company is created with is not a choice: such a company follows System Branding (_nc_bar_color)
export const DEFAULT_ACCENT = "#0D7FA5";
export const DEFAULT_BUTTONS = "#0D7FA5";

const OPTIONS = {
    "data-nc-bar-height": "nc_bar_height",
    "data-nc-bar-shape": "nc_bar_shape",
    "data-nc-bar-marker": "nc_bar_marker",
    "data-nc-bar-menu": "nc_bar_menu",
};

export function isColour(value) {
    return HEX.test(value || "");
}

/** The accent the bar is really made from. */
export function accentOf(data) {
    const own = data.nc_primary_color;
    if (isColour(own) && own.toUpperCase() !== DEFAULT_ACCENT) {
        return own;
    }
    return isColour(data.nc_system_accent) ? data.nc_system_accent : DEFAULT_ACCENT;
}

/** The small mark beside a name on a colour band: the company's own second colour; nothing (the brand's saffron) when it
 *  chose none; the text's colour where saffron would sink into an accent of the same family. */
export function markOf(data, accent) {
    const second = data.nc_secondary_color;
    if (isColour(second) && ![accent.toUpperCase(), DEFAULT_BUTTONS].includes(second.toUpperCase())) {
        return second;
    }
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(accent.slice(i, i + 2), 16));
    const [max, min] = [Math.max(r, g, b), Math.min(r, g, b)];
    const hue = max === r && max > min ? (60 * (g - b)) / (max - min) : -1;
    return hue >= 15 && hue <= 60 && max - min > 0.35 * max ? "currentColor" : null;
}

/** {attributes, properties}: null = "take it away", so an element never keeps half of its earlier look. */
export function lookOf(data) {
    const colour = (name) => (isColour(data[name]) ? data[name] : null);
    const accent = accentOf(data);
    const attributes = { "data-navbar-style": data.nc_bar_style || "navy" };
    for (const [attribute, name] of Object.entries(OPTIONS)) {
        attributes[attribute] = data[name] || null;
    }
    attributes["data-nc-bar-own"] = colour("nc_bar_background") && "1";
    attributes["data-nc-buttons"] = colour("nc_secondary_color") ? null : "accent";
    attributes["data-nc-page"] = colour("nc_page_color") || data.nc_bar_style === "card" ? "1" : null;
    attributes["data-nc-surfaces"] = data.nc_accent_surfaces ? "accent" : null;
    return {
        attributes,
        properties: {
            "--brand": accent,
            "--nc-color-primary": colour("nc_primary_color") || accent,
            "--nc-color-secondary": colour("nc_secondary_color") || accent,
            "--nc-bar-own": colour("nc_bar_background"),
            "--nc-page-own": colour("nc_page_color"),
            "--nc-mark": markOf(data, accent),
        },
    };
}

/**
 * @param {HTMLElement} element
 * @param {Object} data the company's values
 * @param {Object} [options]
 * @param {boolean} [options.nested] an element inside the page: a colour it does not have must not be inherited
 */
export function applyLook(element, data, { nested = false } = {}) {
    const { attributes, properties } = lookOf(data);
    for (const [name, value] of Object.entries(attributes)) {
        if (value) {
            element.setAttribute(name, value);
        } else {
            element.removeAttribute(name);
        }
    }
    for (const [name, value] of Object.entries(properties)) {
        if (value) {
            element.style.setProperty(name, value);
        } else if (nested) {
            element.style.setProperty(name, "initial");
        } else {
            element.style.removeProperty(name);
        }
    }
}
