import { Message } from "@mail/core/common/message";
import { Message as MessageRecord } from "@mail/core/common/message_model";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";

patch(MessageRecord.prototype, {
    setup() {
        super.setup(...arguments);
        this.smbActions = [];
    },
});

patch(Message.prototype, {
    setup() {
        super.setup(...arguments);
        this.smbOrm = useService("orm");
        this.smbActionService = useService("action");
    },

    async runSmbAction(id) {
        const action = await this.smbOrm.call("smb.chat.action", "action_run", [[id]]);
        if (action && typeof action === "object") {
            await this.smbActionService.doAction(action);
        }
    },
});
