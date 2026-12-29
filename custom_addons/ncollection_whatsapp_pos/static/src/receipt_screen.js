import { ReceiptScreen } from "@point_of_sale/app/screens/receipt_screen/receipt_screen";
import { patch } from "@web/core/utils/patch";

patch(ReceiptScreen.prototype, {
    showPhoneInput() {
        return super.showPhoneInput() || this.pos.config.nc_wa_offered;
    },
    actionSendReceiptOnWhatsapp() {
        this.sendReceipt.call({
            action: "action_nc_send_receipt_on_whatsapp",
            destination: this.state.phone,
            name: "WhatsApp",
        });
    },
});
