/** @odoo-module **/
// The history panel stands beside a form only when both fit. Odoo looks at the window (1400px and more); with the
// application sidebar open the form itself is narrower than that, and the lines of an invoice were cut. Under 1180px of
// room for the form the panel goes below it, with Odoo's own bottom layout.
import { browser } from "@web/core/browser/browser";
import { patch } from "@web/core/utils/patch";
import "@mail/chatter/web/form_renderer"; // its patch first: this one adjusts its answer
import { FormRenderer } from "@web/views/form/form_renderer";

export const SIDE_CHATTER_ROOM = 1180;

patch(FormRenderer.prototype, {
    mailLayout() {
        const layout = super.mailLayout(...arguments);
        if (layout !== "SIDE_CHATTER") {
            return layout;
        }
        const room = document.querySelector(".o_action_manager")?.clientWidth || browser.innerWidth;
        return room >= SIDE_CHATTER_ROOM + 380 ? layout : "BOTTOM_CHATTER";
    },
});
