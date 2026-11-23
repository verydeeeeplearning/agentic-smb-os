import { expect, test } from "@odoo/hoot";
import { defineMailModels } from "@mail/../tests/mail_test_helpers";
import {
    contains,
    getService,
    mountWithCleanup,
    patchWithCleanup,
} from "@web/../tests/web_test_helpers";
import { WebClient } from "@web/webclient/webclient";
import { TodayAction } from "@agentic_smb_workspace/today/today_action";

defineMailModels();

test("Today presents the role's work and opens the selected decision or number", async () => {
    await mountWithCleanup(WebClient);
    const data = {
        site_label: "성수 사업장",
        sections: [
            { key: "workspace.decisions", kind: "decision_cards", title: "결정할 것", count: 1, action: "inbox",
                items: [{ id: 7, title: "생수를 발주하시겠습니까?", action: "ordered-decision" }] },
            { key: "workspace.numbers", kind: "number", title: "아침 숫자", items: [
                { id: "sales", title: "어제 매출", value: 128400, unit: "원", action: "sales" },
                { id: "purchase", title: "오늘 발주 예정", value: 10000, unit: "원" },
                { id: "stock", title: "모자란 품목", value: null, unit: "개" },
            ] },
            { key: "workspace.runs", kind: "list", title: "Agent가 한 일", items: [] },
            { key: "workspace.tasks", kind: "list", title: "내 할 일", items: [] },
        ],
    };
    patchWithCleanup(getService("http"), {
        async get(route, ...params) {
            return route === "/smb/v1/home" ? data : super.get(route, ...params);
        },
    });
    patchWithCleanup(TodayAction.prototype, {
        open(action) {
            expect.step(action);
        },
    });
    await getService("action").doAction({
        type: "ir.actions.client",
        name: "오늘",
        tag: "agentic_smb_workspace.today",
    });
    expect(".o_smb_today_section").toHaveCount(4);
    expect(".o_smb_today_metric").toHaveCount(3);
    expect(".o_smb_today_site").toHaveText("성수 사업장");
    expect('[data-section="workspace.tasks"] .o_smb_today_empty').toHaveText("지금 할 일이 없습니다.");
    expect(".o_smb_today_value").toHaveText("128,400원");
    await contains(".o_smb_today_row").click();
    await contains(".o_smb_today_value").click();
    expect.verifySteps(["ordered-decision", "sales"]);
    const board = document.querySelector(".o_smb_today_board");
    expect(getComputedStyle(board).gridTemplateColumns.split(" ").length).toBe(window.innerWidth <= 700 ? 1 : 2);
});
