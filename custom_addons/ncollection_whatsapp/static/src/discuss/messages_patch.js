import { Thread } from "@mail/core/common/thread";
import { patch } from "@web/core/utils/patch";

patch(Thread.prototype, {
    /** Each message of ours shows its own ticks, so none is joined to the one before. */
    isSquashed(msg, prevMsg) {
        return !(this.props.thread.isWhatsapp && msg.nc_wa_status) && super.isSquashed(msg, prevMsg);
    },
});
