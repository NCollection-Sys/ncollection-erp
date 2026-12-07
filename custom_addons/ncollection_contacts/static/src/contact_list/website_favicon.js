/** @odoo-module **/
// Website link with the site's icon (fetched and checked by the server, see models/favicon.py).
// The image is always served by THIS server (/web/image), never loaded from the contact's site.
import { registry } from "@web/core/registry";
import { UrlField, urlField } from "@web/views/fields/url/url_field";

export class NcWebsiteFaviconField extends UrlField {
    static template = "ncollection_contacts.NcWebsiteFaviconField";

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
