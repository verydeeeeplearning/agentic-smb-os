import { Component, onMounted, onWillUnmount, t, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { _t } from "@web/core/l10n/translation";

const SLOT_NAMES = {
    instruction: _t("Agent에게 맡길 내용"), output: _t("결과 형식"), calls: _t("최대 모델 호출"),
    input_bytes: _t("최대 입력 크기"), source: _t("자료"), days: _t("며칠 치"), filter: _t("조건"),
    operation: _t("계산 방식"), rule: _t("기억할 규칙"), role: _t("담당 역할"), text: _t("질문"),
    hours: _t("답변 기한 (시간)"), scope: _t("범위"), limit_minor: _t("한도 (원)"),
    amount_minor: _t("최대 금액 (원)"), document: _t("만들 문서"), channel: _t("알림 위치"),
    kind: _t("기다릴 기준"), minutes: _t("기다릴 시간 (분)"),
};
const VALUES = {
    button: _t("버튼 누름"), time: _t("시각"), upload: _t("자료 올림"), data: _t("자료 변경"),
    weekly: _t("요일과 시각"), interval: _t("일정 간격"), business_day_close: _t("영업일 마감 뒤"),
    per_order: _t("발주 한 건"), per_day: _t("하루 합계"), purchase_order: _t("발주서"),
    sale_order: _t("판매 주문"), item_amounts: _t("품목별 수량"),
    choice: _t("선택"), number: _t("숫자"), text: _t("글"), products: _t("상품"), rules: _t("업무 규칙"),
    sales: _t("매출"), purchases: _t("발주"), inventory: _t("재고"), answer: _t("답변"), decision: _t("결정"),
    "data_format.batch_imported": _t("자료 가져오기"), "pos_sales.day_reconciled": _t("POS 영업일 대조"),
};
const DAYS = [_t("월"), _t("화"), _t("수"), _t("목"), _t("금"), _t("토"), _t("일")];

export class FlowSentenceField extends Component {
    static template = "agentic_smb_flow.FlowSentenceField";
    props = useProps({ ...standardFieldProps, specField: t.string() });
    get spec() {
        return this.props.record.data[this.props.specField] || {};
    }
    get values() {
        return this.props.record.data[this.props.name] || {};
    }
    get slots() {
        return Object.entries(this.spec.slots || {});
    }
    label(key, rule) {
        return rule.label || SLOT_NAMES[key] || key;
    }
    choiceName(key, rule) {
        return rule.names?.[key] || VALUES[key] || key;
    }
    value(key, fallback = "") {
        return this.values[key] ?? fallback;
    }
    dayLabel(day) {
        return DAYS[day];
    }
    get isTrigger() {
        return this.props.name === "trigger_data";
    }
    get days() {
        return DAYS.map((_day, index) => index);
    }
    updateDay(event, day) {
        const selected = new Set(this.value("weekdays", []));
        if (event.target.checked) {
            selected.add(day);
        } else {
            selected.delete(day);
        }
        return this.update("weekdays", [...selected].sort());
    }
    update(key, value, type) {
        if (type === "integer" || type === "money") {
            value = value === "" ? null : Number(value);
        }
        let data = { ...this.values, [key]: value };
        if (this.isTrigger && key === "kind") {
            data = { kind: value };
            if (value === "time") {
                Object.assign(data, { mode: "interval", minutes: 60 });
            }
        } else if (this.isTrigger && key === "mode") {
            data = value === "weekly" ? { kind: "time", mode: value, at: "21:00", weekdays: [0, 1, 2, 3, 4] } :
                { kind: "time", mode: value, minutes: 60 };
        }
        return this.props.record.update({ [this.props.name]: data });
    }
    get inputType() {
        return { text: "text", identifier: "text", function: "text", integer: "number", money: "number", time: "time" };
    }
}

export class FlowRunPoll extends Component {
    static template = "agentic_smb_flow.FlowRunPoll";
    props = useProps(standardFieldProps);
    setup() {
        onMounted(() => this.schedule());
        onWillUnmount(() => {
            this.closed = true;
            clearTimeout(this.timer);
        });
    }
    get text() {
        return this.props.record.data[this.props.name];
    }
    schedule() {
        const status = this.props.record.data.status;
        if (!this.closed && !["verified", "failed", "stopped"].includes(status)) {
            this.timer = setTimeout(async () => {
                try {
                    await this.props.record.load();
                } catch {
                    // Keep showing the last result during a connection failure.
                } finally {
                    this.schedule();
                }
            }, 1500);
        }
    }
}

registry.category("fields").add("smb_flow_sentence", {
    component: FlowSentenceField,
    supportedTypes: ["json"],
    extractProps: ({ options }) => ({ specField: options.spec_field || "slots" }),
});
registry.category("fields").add("smb_flow_run_poll", { component: FlowRunPoll, supportedTypes: ["text"] });
