import { Component, onMounted, onWillUnmount, proxy, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

const ACTIVE = new Set(["queued", "running"]);

export class BuildRequestStatus extends Component {
    static template = "agentic_smb.BuildRequestStatus";
    props = useProps(standardFieldProps);

    setup() {
        this.state = proxy({ status: this.props.record.data[this.props.name], label: null, allowance: null });
        onMounted(() => this.refresh());
        onWillUnmount(() => {
            this.destroyed = true;
            clearTimeout(this.timer);
        });
    }

    get statusLabel() {
        if (this.state.label) {
            return this.state.label;
        }
        return this.props.record.fields[this.props.name].selection.find(([value]) => value === this.state.status)?.[1] || "";
    }

    get allowanceLabel() {
        if (this.state.allowance === null) {
            return _t("남은 제작 한도 확인 전");
        }
        return _t("남은 제작 한도 %s마이크로달러", this.state.allowance.toLocaleString());
    }

    async refresh() {
        try {
            const reference = this.props.record.data.public_id;
            const response = await fetch(`/smb/v1/build_status/${encodeURIComponent(reference)}`);
            if (response.status === 401 || response.status === 403 || response.status === 404) {
                return;
            }
            if (response.ok) {
                const result = await response.json();
                if (!this.destroyed) {
                    Object.assign(this.state, { status: result.status, label: result.label, allowance: result.allowance });
                }
            }
        } catch {
            // Keep the last received state during a temporary connection failure.
        }
        if (!this.destroyed && ACTIVE.has(this.state.status)) {
            this.timer = setTimeout(() => this.refresh(), 1500);
        }
    }
}

registry.category("fields").add("smb_build_request_status", { component: BuildRequestStatus, supportedTypes: ["selection"] });
