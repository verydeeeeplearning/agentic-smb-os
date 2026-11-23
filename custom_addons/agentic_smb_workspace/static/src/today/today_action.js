import { Component, onWillStart, proxy, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Layout } from "@web/search/layout";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

const amounts = new Intl.NumberFormat("ko-KR");

export class TodayAction extends Component {
    static template = "agentic_smb_workspace.Today";
    static components = { Layout };
    props = useProps(standardActionServiceProps);

    setup() {
        this.action = useService("action");
        this.http = useService("http");
        this.state = proxy({ site: "", sections: [], failed: false });
        this.display = { controlPanel: { actions: true } };
        this.env.config.setDisplayName(this.props.action.name || _t("오늘"));
        onWillStart(() => this.load());
    }

    async load() {
        this.state.failed = false;
        try {
            const data = await this.http.get("/smb/v1/home");
            if (!Array.isArray(data.sections)) {
                throw new Error("Today response has no sections");
            }
            this.state.site = data.site_label;
            this.state.sections = data.sections;
        } catch {
            this.state.failed = true;
        }
    }

    open(action) {
        return this.action.doAction(action);
    }

    emptyMessage(section) {
        if (section.kind === "decision_cards") {
            return _t("지금 결정할 일이 없습니다.");
        }
        if (section.key === "workspace.runs") {
            return _t("아직 완료된 Agent 업무가 없습니다.");
        }
        return _t("지금 할 일이 없습니다.");
    }

    numberText(item) {
        return item.value == null ? "—" : amounts.format(item.value) + item.unit;
    }
}

registry.category("actions").add("agentic_smb_workspace.today", TodayAction);
