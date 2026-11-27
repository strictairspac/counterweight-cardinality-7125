import { api } from "../api/workbench.js";
import { errorText, field } from "../components/common/fields.js";
import { empty, pageHeading, section } from "../components/common/panel.js";
import { table } from "../components/common/table.js";
import { submit } from "../hooks/submit.js";
import { navigate } from "../router/router.js";
import { el } from "../utils/dom.js";

function queueForm(config, selected) {
  const form = el("form", {class: "queue-form"},
    field(config.parameter_label, el("input", {
      name: "parameter", type: "number", min: 1, max: config.max_parameter, required: true, value: config.default_parameter,
    })),
    el("button", {type: "submit"}, "提交执行"), errorText());
  submit(form, async values => {
    const run = await api.enqueue(selected.id, {parameter: Number(values.get("parameter"))});
    navigate(`runs/${run.id}`);
  });
  return form;
}

function registration(config, selected) {
  const data = selected ? JSON.stringify(selected.payload, null, 2) : "{}";
  const form = el("form", {id: "case-form"},
    field("名称", el("input", {name: "title", required: true, minlength: 2, maxlength: 120, value: selected ? `${selected.title} · 复演` : ""})),
    field("说明", el("input", {name: "description", maxlength: 420, value: selected?.description || ""})),
    field(`${config.unit}内容`, el("textarea", {name: "payload", spellcheck: "false", required: true, rows: 12}, data),
      selected ? "可以保留演示数据，也可以编辑 JSON 后保存。" : "输入业务 JSON。"),
    errorText(), el("button", {type: "submit"}, "保存资料"));
  submit(form, async values => {
    let payload;
    try {
      payload = JSON.parse(values.get("payload"));
    } catch {
      throw new Error("资料 JSON 无法解析，请检查括号、引号和逗号");
    }
    const entry = await api.createCase({title: values.get("title"), description: values.get("description"), payload});
    navigate(`cases/${entry.id}`);
  });
  return form;
}

function reportIntake(user) {
  const output = el("pre", {class: "json-output", "data-testid": "report-intake-output"}, "受理结果会显示在这里。");
  const issue = errorText();
  const batchInput = el("input", {name: "batch", required: true, maxlength: 64, value: "GYS-2411"});
  const endInput = el("input", {name: "end", type: "number", min: 1, value: "3"});
  const recordsInput = el("textarea", {
    name: "records", rows: 8, spellcheck: "false",
  }, JSON.stringify([
    {number: 1, piece: "CP-01", mass: "轻档", slot: "紧槽"},
    {number: 3, piece: "CP-03", mass: "重档", slot: "宽槽"},
    {number: 2, piece: "CP-02", mass: "重档", slot: "紧槽"},
    {number: 5, piece: "CP-05", mass: "轻档", slot: "宽槽"},
  ], null, 2));

  async function runAction(action) {
    issue.textContent = "";
    try {
      const batch = batchInput.value.trim();
      const end = Number(endInput.value);
      if (!batch) throw new Error("请填写供货批次");
      const result = await action(batch, end);
      output.textContent = JSON.stringify(result, null, 2);
    } catch (error) {
      issue.textContent = error.message;
    }
  }

  const receiveButton = el("button", {type: "button", onclick: () => runAction(async (batch) => {
    let records;
    try {
      records = JSON.parse(recordsInput.value);
    } catch {
      throw new Error("报号 JSON 无法解析，请检查括号、引号和逗号");
    }
    return api.receiveReports(batch, records);
  })}, user.role === "operator" ? "受理报号（重试不重复记件）" : "仅操作员可受理");
  receiveButton.disabled = user.role !== "operator";

  const stateButton = el("button", {type: "button", onclick: () => runAction((batch, end) => api.reportBatch(batch, end))}, "查看末号状态");
  const canIssue = user.role === "operator" || user.role === "reviewer";
  const issueButton = el("button", {type: "button", onclick: () => runAction((batch, end) => api.issueHandoff(batch, end))},
    canIssue ? "补齐后出交接号" : "仅操作员/复核员可出交接号");
  issueButton.disabled = !canIssue;

  return section("供货报号与末号交接",
    el("p", {class: "help"}, "每批从 1 号起编；相同内容重试幂等，同号不同内容返回冲突。大于末号的来件会保留，但不进入本次交接。"),
    el("div", {class: "form-grid"},
      field("供货批次", batchInput),
      field("交接末号", endInput, "检查 1 到末号是否齐全。")),
    field("分次报号 JSON", recordsInput, "可乱序填写；同一物件可用更大号码的记录补报/覆盖档位。"),
    el("div", {class: "button-row"}, receiveButton, stateButton, issueButton),
    issue,
    output);
}

export async function casesPage(config, user, route) {
  const cases = await api.cases();
  const selected = cases.find(item => item.id === route.id) ?? cases.at(-1);
  const operator = user.role === "operator";
  return el("div", {class: "page"},
    pageHeading(config.modules[1], `${config.unit} · ${config.fixture}`),
    section("资料目录", cases.length ? table(["编号", "名称", "说明", "操作"], cases.map(item =>
      [item.code, item.title, item.description,
        el("a", {href: `#cases/${item.id}`, "aria-current": item.id === selected?.id ? "true" : null}, "选用")]), "资料目录") :
      empty("这里还没有资料。")),
    reportIntake(user),
    el("div", {class: "split case-split"},
      section(selected ? selected.title : "等待选择资料", selected ?
        [el("p", {}, selected.description), operator ? queueForm(config, selected) : empty("当前账号可查看此资料。"),
          el("details", {}, el("summary", {}, "查看业务数据"), el("pre", {}, JSON.stringify(selected.payload, null, 2)))] :
        empty("先登记一条资料，再提交执行。")),
      operator ? section("登记新资料", registration(config, selected)) : null));
}
