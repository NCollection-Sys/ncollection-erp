import { patch } from "@web/core/utils/patch";
import { useExternalListener } from "@odoo/owl";
import { UserSwitch } from "@web/core/user_switch/user_switch";

/**
 * Odoo's own list of the users who signed in from this browser, opened beside the form instead of replacing it.
 * The list, its storage and the filling of the form are Odoo's; only where and when it shows changes.
 */
patch(UserSwitch.prototype, {
    setup() {
        super.setup(...arguments);
        this.state.displayUserChoice = false;
        this.form.classList.remove("d-none");
        this.form.querySelector(":placeholder-shown")?.focus();
        useExternalListener(document, "click", (ev) => {
            if (!ev.target.closest(".o_nc_login__users, .o_nc_login__choose")) {
                this.state.displayUserChoice = false;
            }
        });
        useExternalListener(document, "keydown", (ev) => {
            if (ev.key === "Escape") {
                this.state.displayUserChoice = false;
            }
        });
    },

    toggleFormDisplay() {
        this.state.displayUserChoice = !this.state.displayUserChoice && this.state.users.length > 0;
    },

    fillForm(login = "") {
        this.form.querySelector("input#login").value = login;
        this.form.querySelector("input#password").value = "";
        this.state.displayUserChoice = false;
        this.form.querySelector(login ? "input#password" : "input#login").focus();
    },
});
