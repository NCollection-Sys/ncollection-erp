/** @odoo-module **/
// "Write with AI" in every rich text editor: improve, shorten, change the tone, or a request in the person's own words,
// on the selected text (or, with nothing selected, a new text at the cursor). The text is shown first; it goes in only
// when the person presses Insert.
import { Component, useState } from "@odoo/owl";
import { ChatGPTDialog } from "@html_editor/main/chatgpt/chatgpt_dialog";
import { Plugin } from "@html_editor/plugin";
import { MAIN_PLUGINS } from "@html_editor/plugin_sets";
import { withSequence } from "@html_editor/utils/resource";
import { _t } from "@web/core/l10n/translation";
import { user } from "@web/core/user";
import { useAutofocus } from "@web/core/utils/hooks";

export class NcAiTextDialog extends ChatGPTDialog {
    static template = "ncollection_ai.TextDialog";
    static props = { ...ChatGPTDialog.props, originalText: String };

    setup() {
        super.setup();
        this.state = useState({ ...this.state, conversationHistory: [], messages: [], ask: "", busy: false });
        useAutofocus({ refName: "ask" });
        this.choices = [
            [_t("Improve"), "Improve this text: correct mistakes and make it clear. Keep its language and meaning."],
            [_t("Shorten"), "Make this text shorter. Keep its language and every fact."],
            [_t("Lengthen"), "Expand this text a little without inventing facts. Keep its language."],
            [_t("Formal"), "Rewrite this text in a formal business tone. Keep its language."],
            [_t("Friendly"), "Rewrite this text in a friendly, polite tone. Keep its language."],
        ];
    }
    get answer() {
        return this.state.messages.at(-1);
    }
    async write(ask) {
        const instruction = (ask || this.state.ask).trim();
        if (!instruction || this.state.busy) {
            return;
        }
        this.state.busy = true;
        // The next request works on what is shown, so "shorter" can be pressed twice.
        const text = this.answer && !this.answer.isError ? this.answer.text : this.props.originalText;
        this.state.conversationHistory = [{ role: "text", content: text }];
        await this.generate(instruction, (content, isError) => {
            const id = Date.now();
            this.state.messages.push({ id, text: content, isError: Boolean(isError) });
            this.state.selectedMessageId = isError ? null : id;
            this.state.busy = false;
        });
    }
}

class NcAiTextButton extends Component {
    static template = "ncollection_ai.TextButton";
    static props = ["*"];
}

export class NcAiTextPlugin extends Plugin {
    static id = "nc_ai_text";
    static dependencies = ["baseContainer", "selection", "history", "dom", "sanitize", "dialog"];
    resources = {
        toolbar_groups: withSequence(49, { id: "nc_ai" }),
        toolbar_items: [{
            id: "nc_ai_text", groupId: "nc_ai", description: _t("Write with AI"), Component: NcAiTextButton,
            isAvailable: (selection) => !selection.isCollapsed && Boolean(user.userId),
            props: { onClick: () => this.open() },
        }],
        user_commands: [{ id: "ncAiText", title: _t("Write with AI"), description: _t("Describe the text you need"),
                          icon: "fa-magic", run: () => this.open() }],
        powerbox_items: [{ categoryId: "structure", commandId: "ncAiText" }],
    };
    open() {
        const selection = this.dependencies.selection.getEditableSelection();
        this.dependencies.dialog.addDialog(NcAiTextDialog, {
            originalText: selection.textContent() || "",
            baseContainer: this.dependencies.baseContainer.getDefaultNodeName(),
            sanitize: this.dependencies.sanitize.sanitize,
            insert: (content) => {
                this.dependencies.dom.insert(content);
                this.dependencies.history.addStep();
            },
        });
    }
}
MAIN_PLUGINS.push(NcAiTextPlugin);
