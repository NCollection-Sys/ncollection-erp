/** @odoo-module **/
// Website link with the site's icon (fetched and checked by the server, see models/favicon.py).
// The image is always served by THIS server (/web/image), never loaded from the contact's site.
// N11 lazy loading: a row shown with a website whose icon was never queued asks the server to queue it (one debounced
// call for all the rows of a render); the server only changes the state and wakes its fetch job.
import { onMounted } from "@odoo/owl";
import { rpc } from "@web/core/network/rpc";
import { registry } from "@web/core/registry";
import { UrlField, urlField } from "@web/views/fields/url/url_field";

const pending = new Set();
let timer = null;

function queue(id) {
    pending.add(id);
    clearTimeout(timer);
    timer = setTimeout(() => {
        const ids = [...pending];
        pending.clear();
        rpc("/web/dataset/call_kw/res.partner/nc_favicon_queue", {
            model: "res.partner", method: "nc_favicon_queue", args: [ids], kwargs: {},
        }).catch(() => {});
    }, 400);
}

export class NcWebsiteFaviconField extends UrlField {
    static template = "ncollection_contacts.NcWebsiteFaviconField";

    setup() {
        super.setup();
        onMounted(() => {
            const data = this.props.record.data;
            const partnerId = this.props.record.resModel === "res.partner" ? this.props.record.resId
                : data.partner_id && data.partner_id.id;
            const state = data.nc_favicon_state || data.nc_partner_favicon_state;
            if (partnerId && data[this.props.name] && state === "none") {
                queue(partnerId);
            }
        });
    }

    get ncIconUrl() {
        const data = this.props.record.data;
        const state = data.nc_favicon_state || data.nc_partner_favicon_state;
        if (state !== "ok") {
            return false;
        }
        if (this.props.record.resModel === "mailing.contact") {
            const partner = data.partner_id;
            return partner && partner.id ? `/web/image/res.partner/${partner.id}/nc_favicon/16x16` : false;
        }
        return this.props.record.resId ? `/web/image/res.partner/${this.props.record.resId}/nc_favicon/16x16` : false;
    }
}

registry.category("fields").add("nc_website_favicon", {
    ...urlField,
    component: NcWebsiteFaviconField,
});
