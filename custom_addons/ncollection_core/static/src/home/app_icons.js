/** @odoo-module **/
// The applications carry the same icons in the menu search as on Home and in the sidebar.
import { registry } from "@web/core/registry";
import { iconOfMenu } from "./home_looks";

const providers = registry.category("command_provider");
const menuProvider = providers.get("menu");
providers.add("menu", {
    ...menuProvider,
    async provide(env, options) {
        const commands = await menuProvider.provide(env, options);
        const apps = env.services.menu.getApps();
        for (const command of commands.filter((item) => item.category === "apps")) {
            const app = apps.find((item) => item.name === command.name);
            const icon = app && iconOfMenu(app.xmlid);
            if (icon) {
                command.props = { webIconData: icon };
            }
        }
        return commands;
    },
}, { force: true });
