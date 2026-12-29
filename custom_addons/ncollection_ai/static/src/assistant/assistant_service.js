/** @odoo-module **/
// The assistant's one shared state, used by the top bar button and the panel. Every decision (who may use it, what it may
// do, what a card saves) is the server's (ncollection.ai.assistant); this only shows it.
import { reactive } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { router } from "@web/core/browser/router";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";

const MODEL = "ncollection.ai.assistant";
const KEY = `nc_ai_open.${user.userId}`;

export const ncAiService = {
    dependencies: ["orm", "action", "notification", "ui"],
    start(env, { orm, action, notification, ui }) {
        const state = reactive({
            enabled: false, open: false, page: false, freeText: false, external: false,
            suggestions: [], agents: [], agentId: false, conversations: [],
            id: false, name: "", messages: [], deep: false,
            showSteps: browser.localStorage.getItem("nc_ai_steps") !== "0",
            busy: false, error: "", unread: false,
        });
        let run = 0; // a new number stops the loop that is running

        const call = (method, args = [], kwargs = {}) => orm.silent.call(MODEL, method, args, kwargs);
        const fail = (error) => {
            state.error = error?.data?.message || error?.message || _t("The assistant could not answer.");
        };
        const lookingAt = () => {
            const controller = action.currentController;
            const props = controller?.props || {};
            const model = props.resModel || router.current.model;
            const id = controller?.currentState?.resId || props.resId || router.current.resId;
            return model ? { model, id: Number.isInteger(id) ? id : false } : null;
        };

        async function refresh() {
            const got = await call("get_state", [lookingAt()]);
            state.enabled = Boolean(got.enabled);
            if (state.enabled) {
                Object.assign(state, {
                    freeText: got.free_text, external: got.external, suggestions: got.suggestions,
                    agents: got.agents, conversations: got.conversations,
                });
            }
        }

        async function loop() {
            const mine = ++run;
            state.busy = true;
            state.error = "";
            let changed = false;
            try {
                for (let more = true; more && mine === run; ) {
                    const got = await call("step", [state.id]);
                    if (mine !== run) {
                        break;
                    }
                    state.messages.push(...got.messages);
                    more = got.more;
                    for (const wanted of got.actions.slice(-1)) {
                        // Leaving the chat page for a screen it opened: the talk goes on beside that screen.
                        state.open = !ui.isSmall;
                        await action.doAction(wanted);
                    }
                    changed = true;
                }
            } catch (error) {
                if (mine === run) {
                    fail(error);
                }
            } finally {
                if (mine === run) {
                    state.busy = false;
                    state.unread = changed && !state.open && !state.page;
                }
            }
        }

        const api = {
            state,
            lookingAt,
            async toggle(open = !state.open) {
                if (state.page) {
                    return; // the whole page is the assistant already
                }
                state.open = open;
                state.unread = false;
                browser.localStorage.setItem(KEY, open && !ui.isSmall ? "1" : "0");
                if (open) {
                    await refresh().catch(() => {});
                }
            },
            refresh,
            async ask({ text, key, agent_id, files = [] }) {
                if (state.busy) {
                    return false;
                }
                state.busy = true;
                state.error = "";
                try {
                    const got = await call("ask", [], {
                        text, key, files, conversation_id: state.id, deep: state.deep,
                        agent_id: agent_id || state.agentId, looking_at: lookingAt(),
                    });
                    if (state.id) {
                        // Cards left open were declined by writing something else.
                        for (const card of state.messages.flatMap((m) => m.cards)) {
                            if (card.state === "pending") {
                                card.state = "declined";
                            }
                        }
                    }
                    state.id = got.id;
                    state.name = got.name;
                    state.messages.push(...got.messages);
                } catch (error) {
                    state.busy = false;
                    fail(error);
                    return false;
                }
                loop();
                return true;
            },
            retry: loop,
            stop() {
                run++;
                state.busy = false;
            },
            async resolve(message, card, accept) {
                if (state.busy) {
                    return;
                }
                state.busy = true;
                state.error = "";
                try {
                    const got = await call("resolve", [message.id, card.key, accept]);
                    const index = state.messages.findIndex((m) => m.id === message.id);
                    state.messages[index] = got.message;
                    const done = got.message.cards.find((c) => c.key === card.key);
                    if (done.state === "done") {
                        action.doAction("soft_reload");
                    }
                    state.busy = false;
                    if (got.more) {
                        loop();
                    }
                } catch (error) {
                    state.busy = false;
                    fail(error);
                }
            },
            fresh() {
                api.stop();
                Object.assign(state, { id: false, name: "", messages: [], error: "" });
                refresh().catch(() => {});
            },
            async load(id) {
                api.stop();
                const got = await call("open_conversation", [id]);
                Object.assign(state, { id: got.id, name: got.name, messages: got.messages, deep: got.deep,
                                       agentId: got.agent_id, error: "" });
            },
            async rename(id, name) {
                state.conversations = await call("update_conversation", [id], { name });
                if (id === state.id) {
                    state.name = name;
                }
            },
            async favourite(conversation) {
                state.conversations = await call("update_conversation", [conversation.id],
                                                 { favourite: !conversation.favourite });
            },
            async remove(id) {
                state.conversations = await call("delete_conversation", [id]);
                if (id === state.id) {
                    api.fresh();
                }
            },
            async search(text) {
                state.conversations = await call("conversations", [], { search: text });
            },
            async logNote(message) {
                const where = lookingAt();
                try {
                    await call("log_note", [message.id, where.model, where.id]);
                    notification.add(_t("Added to the record as a note."), { type: "success" });
                    action.doAction("soft_reload");
                } catch (error) {
                    fail(error);
                }
            },
            toggleSteps() {
                state.showSteps = !state.showSteps;
                browser.localStorage.setItem("nc_ai_steps", state.showSteps ? "1" : "0");
            },
        };
        // After the first screen: the assistant must never delay it.
        browser.setTimeout(() => {
            refresh().then(() => {
                state.open = state.enabled && !ui.isSmall && browser.localStorage.getItem(KEY) === "1";
            }).catch(() => {});
        }, 0);
        return api;
    },
};

registry.category("services").add("nc_ai", ncAiService);
