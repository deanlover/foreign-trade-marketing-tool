// 外贸营销工具 v1.2 前端（无框架，无外部依赖）
"use strict";
let META = null;
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const me = () => $("#me").value;
const today = () => { const d = new Date(); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); };  // 本地日期

async function api(path, method = "GET", body) {
  const r = await fetch(path, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
  const data = await r.json();
  if (r.status === 409) { const e = new Error(data.error); e.dups = data.duplicates; throw e; }
  if (!r.ok) throw new Error(data.error || "出错了");
  return data;
}
function toast(t) { const el = $("#toast"); el.textContent = t; el.style.display = "block"; clearTimeout(toast.t); toast.t = setTimeout(() => (el.style.display = "none"), 3500); }
async function run(fn) { try { return await fn(); } catch (e) { toast(e.message); } }
// 列表项可以是字符串，也可以是 [值, 显示文字]
const opts = (list, sel) => list.map((x) => Array.isArray(x)
  ? `<option value="${esc(x[0])}" ${String(x[0]) === String(sel) ? "selected" : ""}>${esc(x[1])}</option>`
  : `<option ${x === sel ? "selected" : ""}>${esc(x)}</option>`).join("");
const tag = (s) => {
  const cls = { 已核实: "ok", 适合跟进: "ok", 完成: "ok", 可使用: "ok", 需求已核实: "ok", 已确认: "ok", 可找到: "ok", 待核实: "warn", 来源候选: "warn", 待补资料: "warn", 等待: "warn", 未核查: "warn", 待审: "warn", 需修改: "warn", 准备单: "warn", 进行中: "", 失败: "bad", 停用: "bad", 取消: "", "不适合/停止联系": "bad", 已停止联系: "bad", 待核: "warn", 已入库: "ok", 放弃: "", 成交客户: "ok", 复购客户: "ok", 样单客户: "ok", 垃圾: "bad" }[s] || (String(s).startsWith("找不到") ? "bad" : "");
  return `<span class="tag ${cls || ""}">${esc(s)}</span>`;
};
const synth = (x) => (x ? ' <span class="tag synth">合成</span>' : "");
function form(fields, data = {}) {
  return `<div class="grid">${fields.map(([k, label, type, list]) => {
    const v = data[k] == null ? "" : data[k];
    if (type === "select") return `<div><label>${label}</label><select name="${k}">${opts(list, v === "" ? (Array.isArray(list[0]) ? list[0][0] : list[0]) : v)}</select></div>`;
    if (type === "textarea") return `<div style="grid-column:1/-1"><label>${label}</label><textarea name="${k}">${esc(v)}</textarea></div>`;
    return `<div><label>${label}</label><input name="${k}" type="${type || "text"}" value="${esc(v)}"></div>`;
  }).join("")}</div>`;
}
function readForm(el) { const o = {}; el.querySelectorAll("[name]").forEach((i) => (o[i.name] = i.type === "checkbox" ? (i.checked ? 1 : 0) : i.value)); return o; }

// ------------------------------------------------------------ 导航
const VIEWS = { todo: "待我处理", inquiries: "客户需求与草稿", companies: "买家线索", products: "产品资料", imports: "粘贴导入", sweaters: "八款留档采集", outreach: "邮件序列（Dot）", summary: "工作汇总" };
function nav(v, arg) {
  location.hash = v + (arg ? "/" + arg : "");
}
async function render() {
  const [v, arg] = (location.hash.slice(1) || "todo").split("/");
  $("#nav").innerHTML = Object.entries(VIEWS).map(([k, t]) => `<button class="${k === v ? "on" : ""}" onclick="nav('${k}')">${t}</button>`).join("");
  const app = $("#app");
  app.innerHTML = '<div class="empty">加载中…</div>';
  await run(async () => {
    if (v === "todo") return viewTodo(app);
    if (v === "inquiries") return arg ? viewInquiry(app, +arg) : viewInquiries(app);
    if (v === "companies") return arg ? viewCompany(app, +arg) : viewCompanies(app);
    if (v === "imports") return viewImports(app);
    if (v === "sweaters") return viewSweaterBatches(app, arg);
    if (v === "outreach") return viewMail(app);
    if (v === "products") return viewProducts(app);
    if (v === "summary") return viewSummary(app);
  });
}
window.addEventListener("hashchange", render);

// ------------------------------------------------------------ Dot 邮件序列
async function viewMail(app) {
  const root = "/api/outreach/";
  const [stats, companies, sequences] = await Promise.all([api(root + "overview"), api("/api/companies"), api(root + "sequences")]);
  const mock = stats.smtp.mode === "mock";
  const action = (id, type, label) => `<button class="s" data-id="${id}" data-mail="${type}">${label}</button>`;
  app.innerHTML = `<section class="card" id="mail">
    <h2>邮件序列（Dot） · ${mock ? "离线模拟" : "SMTP 已配置"}</h2>
    <div class="row">活动 ${stats.campaigns} · 序列 ${stats.sequences} · 排队 ${stats.queued} · 停止 ${stats.stopped} · 今日已接受（UTC） ${stats.sent_today} / ${stats.daily_limit}
      <button class="s" data-mail="tick" ${mock ? "" : "disabled"}>模拟发送到期邮件</button></div>
    <p class="note">仅处理已审核且到期的轮次。模拟会更新队列和联系记录，不会对外发送。服务接受不代表送达或回复。</p>
    <div class="two"><div><label for="dot-text">Dot CSV 或 JSON 数组</label>
      <textarea id="dot-text" placeholder="公司名称,邮箱,地区,沟通语言,产品线"></textarea>
      <label for="dot-batch">批次号（可选）</label>
      <input id="dot-batch" type="text" placeholder="批次号（可选，跨次导入同批次去重）">
      <div class="row"><button class="s" data-mail="import">导入画像</button><span id="dot-result" role="status"></span></div></div>
    <div><label for="dot-customer">客户</label><select id="dot-customer"><option value="">请选择客户</option>${opts(companies.map(c => [c.id, c.name + " · " + (c.contact_channel || "使用联系人")]))}</select>
      <label for="dot-language">语言</label><select id="dot-language">${opts([["", "按画像（默认 EN）"], "EN", "DE", "FR", "ES", "JA", "ZH"])}</select>
      <div class="row"><button class="b" data-mail="create">生成三轮待审草稿</button></div></div></div>
    ${sequences.map(s => `<article><h3>#${s.id} · ${esc(s.company_name)} · ${esc(s.recipient_email)} · ${esc(s.language)} ${tag(s.status)}
      ${s.status === "approved_queued" && s.rounds.length > 0 && s.rounds.every(q => q.status === "sent_accepted")
        ? tag("已完成") + " <small>可继续登记回复/退订</small>" : ""}</h3>
      ${s.rounds.map(q => `<details><summary>第 ${q.round_no} 轮 · ${esc(q.local_window_label)} · ${esc(q.draft.subject)}
        ${tag(q.draft.status)} ${tag(q.status)} ${tag(q.issues.length ? "安检未通过" : "安检通过")}</summary>
        ${q.issues.length || q.last_error ? `<div class="badbox">${esc([...q.issues, q.last_error].filter(Boolean).join("；"))}</div>` : ""}
        <pre class="draft">${esc(q.draft.body)}</pre></details>`).join("")}
      <div class="row">${s.status === "draft" ? action(s.id, "approve", "审核三轮并入队") : ""}
        ${s.status.startsWith("stopped_") ? "" : action(s.id,"replied","客户已回复") + action(s.id,"unsubscribed","退订") + action(s.id,"rejected","拒联") + action(s.id,"bounced_hard","硬退信")}</div></article>`).join("") || '<p class="empty">尚无邮件序列</p>'}
    </section>`;
  $("#mail").onclick = e => run(async () => {
    const button = e.target.closest("button[data-mail]");
    if (!button || button.disabled) return;
    const { mail, id } = button.dataset;
    const post = (path, body) => api(root + path, "POST", { ...body, by: me() });
    button.disabled = true;
    try {
      let report;
      if (mail === "import") {
        const text = $("#dot-text").value.trim();
        const body = { batch_code: ($("#dot-batch")?.value || "").trim() };
        if (text.startsWith("[")) {
          try { body.records = JSON.parse(text); }
          catch { throw new Error("JSON 格式无效，请检查括号与引号"); }
        } else {
          body.csv_text = text;
        }
        const r = await post("import-dot", body);
        report = `共 ${r.total} 条，新增 ${r.inserted}，补全 ${r.enriched}，重复 ${r.skipped_duplicate + r.skipped_batch_domain_duplicate}，停联 ${r.skipped_stopped}，错误 ${r.errors.length}。${r.errors.join(" ")}`;
      } else if (mail === "create") {
        if (!$("#dot-customer").value) throw new Error("请选择客户");
        await post("sequences", { company_id: +$("#dot-customer").value, language: $("#dot-language").value });
      } else if (mail === "tick") {
        const r = await post("dispatch-tick", { mode: "mock" });
        toast(`模拟接受 ${r.sent} 封，延后 ${r.deferred}，停发 ${r.cancelled}，失败 ${r.failed}`);
      } else if (mail === "approve") {
        const seq = sequences.find(s => s.id === +id);
        if (seq.rounds.some(q => q.issues.length || !["待审", "可使用"].includes(q.draft.status))) throw new Error("请先核对各轮安检和草稿状态");
        if (!confirm(`确认已逐轮核对 ${seq.recipient_email} 的三封邮件，审核为可使用并加入${mock ? "模拟" : "真实 SMTP"}队列？`)) return;
        for (const q of seq.rounds) {
          if (q.draft.status !== "可使用") await api("/api/drafts/" + q.draft_id + "/status", "POST", { status: "可使用", by: me() });
        }
        await post("sequences/" + id + "/approve-queue", { mode: stats.smtp.mode });
      } else {
        if (!confirm("记录“" + button.textContent + "”并停止此序列？退订、拒联和硬退信会更新停联状态。")) return;
        await post("sequences/" + id + "/event", { event_type: mail });
      }
      await render();
      if (report && $("#dot-result")) $("#dot-result").textContent = report;
    } finally {
      button.disabled = false;
    }
  });
}

// ------------------------------------------------------------ 已登记产品留档
const batchApi = "/api/sweater-batches";
const batchStates = { completed: "采集完成", active: "待处理", cancelled: "已取消" };
const sourceStates = { success: "采集成功", failed: "失败", rejected: "受阻", cancelled: "已取消",
  needs_reconciliation: "待对账", in_progress: "进行中或待续", not_started: "未开始", terminal: "已有人工作业结果" };

async function viewSweaterBatches(app, task) {
  if (task && !/^D09-[a-f0-9]{32}$/.test(task)) {
    app.textContent = "批次编号无效";
    return;
  }
  const hash = location.hash;
  if (!task) {
    const { tasks } = await api(batchApi);
    if (location.hash !== hash) return;
    app.innerHTML = `<section class="card"><h2>八款留档采集</h2>
      <p>采集八份已登记的产品页面留档，候选保存至本机业务库。每条资料由业务员核对后决定是否采用。</p>
      <button class="b" id="batch-new">登记新批次</button></section>
      <section class="card"><h2>已有批次</h2>${tasks.length ? `<table><thead><tr><th>批次回执</th><th>登记人</th><th>登记时间</th></tr></thead>
      <tbody>${tasks.map(t => `<tr><td><a href="#sweaters/${encodeURIComponent(t.task_id)}">${esc(t.task_id)}</a></td><td>${esc(t.created_by)}</td><td>${esc(t.created_at)}</td></tr>`).join("")}</tbody></table>` : '<p class="empty">尚无登记批次。</p>'}</section>`;
    let id;
    $("#batch-new").onclick = e => run(async () => {
      const button = e.currentTarget;
      button.disabled = true;
      try {
        id ??= "D09-" + crypto.randomUUID().replace(/-/g, "");
        const result = await api(batchApi, "POST", { task_id: id, employee: me() });
        if (location.hash === hash) nav("sweaters", result.task_id);
      } finally { button.disabled = false; }
    });
    return;
  }
  const path = batchApi + "/" + task;
  const report = await api(path);
  if (location.hash !== hash) return;
  showBatch(report);

  function showBatch(result) {
    const summary = Object.entries(result.counts).filter(([, count]) => count > 0)
      .map(([state, count]) => esc(sourceStates[state] || state) + " " + esc(count) + " 款").join("，");
    const active = result.task_status === "active";
    const canRun = active && result.rows.some(row => ["not_started", "failed", "in_progress"].includes(row.status));
    const rows = result.rows.map(row => {
      const canReview = row.status === "success" && row.candidate_status === "待核" && Number.isSafeInteger(row.import_id);
      const candidate = row.import_id ? "#" + esc(row.import_id) + " · " + esc(row.candidate_status) +
        (row.parsed_by ? "" : " · 仅原文") : "无已绑定候选";
      const facts = [row.reason, row.next_step, row.fragment, row.receipt_ref].filter(Boolean).map(esc).join("<br>");
      return `<tr><td>${esc(row.style)}<br><small>${esc(row.sample_id)}</small></td><td>${tag(sourceStates[row.status] || row.status)}</td>
        <td>${candidate}${canReview ? `<br><button class="s" data-review="${row.import_id}">核对候选</button>` : ""}</td>
        <td>${esc((row.pending_fields || []).join("、"))}<details><summary>处置与原文依据</summary>${facts}</details></td></tr>`;
    }).join("");
    app.innerHTML = `<section class="card"><a href="#sweaters">返回批次列表</a><h2>八款采集回执</h2>
      <p>${esc(task)} · ${esc(batchStates[result.task_status] || result.task_status)}</p>
      <p aria-live="polite">${summary}</p>
      <div class="row">${canRun ? '<button class="b" id="batch-run">开始或继续采集</button>' : ""}
        <button class="s" id="batch-refresh">刷新回执</button>
        ${active ? '<button class="s" id="batch-cancel">取消剩余采集</button>' : ""}</div>
      <p id="batch-progress" role="status"></p></section>
      <section class="card"><table><thead><tr><th>公开款号</th><th>采集状态</th><th>候选</th><th>待核字段及处置</th></tr></thead>
        <tbody>${rows}</tbody></table></section><section id="irev"></section>`;
    const perform = (action, button) => run(async () => {
      const msg = $("#batch-progress");
      button.disabled = true;
      msg.textContent = action === "run" ? "正在读取已登记的本地留档…" : "正在保存取消状态…";
      try {
        await api(path + "/" + action, "POST", {});
        // Read current committed state in case a simultaneous cancel completed during the run.
        const latest = await api(path);
        if (location.hash === hash) showBatch(latest);
      } finally {
        button.disabled = false;
        msg.textContent = "";
      }
    });
    if ($("#batch-run")) $("#batch-run").onclick = e => perform("run", e.currentTarget);
    if ($("#batch-cancel")) $("#batch-cancel").onclick = e => {
      if (confirm("取消这个批次的剩余采集？已保存的候选和回执会保留。")) perform("cancel", e.currentTarget);
    };
    $("#batch-refresh").onclick = () => run(async () => {
      const latest = await api(path);
      if (location.hash === hash) showBatch(latest);
    });
    app.querySelectorAll("[data-review]").forEach(button => {
      button.onclick = () => run(async () => {
        await reviewImport(Number(button.dataset.review));
        if (location.hash === hash) $("#irev").scrollIntoView();
      });
    });
  }
}

// ------------------------------------------------------------ 待我处理
async function viewTodo(app) {
  const tasks = await api("/api/tasks?owner=" + encodeURIComponent(me()));
  const s = await api("/api/summary?days=7&scope=全部");
  const noNext = s["缺下一行动的未结束事项"].filter((i) => i.owner === me());
  app.innerHTML = `
  <div class="card"><h2>待我处理（${esc(me())}）</h2>
    <p class="note">先在邮箱、Alibaba 等原渠道查看新回复；本工具不接渠道，不会自动收到消息。</p>
    ${taskTable(tasks)}
  </div>
  ${noNext.length ? `<div class="card"><h2>缺下一行动的未结束事项</h2><div class="warnbox">每条未结束需求都要有负责人和下一行动，等待客户也要排下次检查日期。</div>
    <table>${noNext.map((i) => `<tr class="click" onclick="nav('inquiries',${i.id})"><td>${esc(i.company_name)}</td><td>${esc(i.title)}</td><td>${tag(i.status)}</td><td>${esc(i.owner)}</td></tr>`).join("")}</table></div>` : ""}
  ${!META.current_employee && s["计数"]["新增公司"] + s["采购事项按状态"]["待补资料"].length === 0 && !tasks.length ? `<div class="card"><h2>还没有记录</h2><p>可以先从“买家线索”录入公司，或加载一条合成演练数据看看流程（标记为合成，不是真实客户）。</p><button class="s" onclick="seedDemo()">加载合成演练</button></div>` : ""}`;
}
function taskTable(tasks, showInq = true) {
  if (!tasks.length) return '<div class="empty">暂无待办</div>';
  const d = today();
  return `<table><tr><th>计划日期</th><th>下一行动</th>${showInq ? "<th>公司 / 事项</th>" : ""}<th>负责人</th><th>状态</th><th></th></tr>
  ${tasks.map((t) => `<tr><td>${t.due_date && t.due_date < d && !["完成", "取消"].includes(t.status) ? `<span class="tag bad">${esc(t.due_date)} 逾期</span>` : esc(t.due_date || "未排")}</td>
    <td>${esc(t.action)}${t.reason ? `<div class="note">原因：${esc(t.reason)}</div>` : ""}${t.result ? `<div class="note">结果：${esc(t.result)}</div>` : ""}</td>
    ${showInq ? `<td>${t.inquiry_id ? `<a onclick="nav('inquiries',${t.inquiry_id})">${esc(t.company_name || "")} / ${esc(t.inquiry_title || "")}</a> ${t.inquiry_status ? tag(t.inquiry_status) : ""}` : esc(t.company_name || "")}</td>` : ""}
    <td>${esc(t.owner)}</td><td>${tag(t.status)}</td>
    <td style="white-space:nowrap">${["完成", "取消"].includes(t.status) ? "" : `${t.status === "进行中" ? "" : `<button class="s" onclick="taskSet(${t.id},'进行中')">进行中</button> `}<button class="s" onclick="taskDone(${t.id})">完成</button> <button class="s" onclick="taskSet(${t.id},'等待')">等待</button> <button class="s" onclick="taskSet(${t.id},'失败')">失败</button> <button class="s" onclick="taskSet(${t.id},'取消')">取消</button>`}</td></tr>`).join("")}</table>`;
}
async function taskDone(id) {
  const result = prompt("实际结果（按实际发生填写）：", "");
  if (result === null) return;
  await run(async () => { await api("/api/tasks/" + id, "PUT", { status: "完成", result }); toast("已完成。需求状态不会因此自动改变，请记得排下一行动。"); render(); });
}
async function taskSet(id, status) {
  let reason = "";
  if (status !== "进行中") { reason = prompt(status + "的原因：", ""); if (!reason) return; }
  await run(async () => { await api("/api/tasks/" + id, "PUT", { status, reason }); render(); });
}
async function seedDemo() { await run(async () => { const r = await api("/api/seed-demo", "POST", {}); toast("已加载合成演练"); nav("inquiries", r.inquiry_id); }); }

// ------------------------------------------------------------ 产品资料
const P_FIELDS = () => [["name", "产品名称*"], ["code", "款号/来源编号"], ["category", "人群", "select", ["", ...META.categories]],
  ["material", "成分（原值）"], ["material_status", "成分状态", "select", META.fact_status], ["material_basis", "成分依据"],
  ["moq", "普通起订量（含单位）"], ["moq_status", "普通起订量状态", "select", META.fact_status],
  ["moq_custom", "定制起订量（写明哪类定制、单位）"], ["moq_custom_status", "定制起订量状态", "select", META.fact_status],
  ["sizes", "尺码"], ["sizes_status", "尺码状态", "select", META.fact_status], ["measurements", "成衣测量依据（不要填包装尺寸）"],
  ["sample_terms", "样品条件"], ["sample_status", "样品状态", "select", META.fact_status],
  ["lead_time", "生产/运输时间"], ["lead_status", "时间状态", "select", META.fact_status], ["customization", "可定制项（会公开，勿写价格/客户）"],
  ["asset_refs", "素材引用"], ["asset_license_status", "素材授权", "select", META.fact_status], ["source_ref", "来源地址/文件"], ["source_version", "来源日期/版本"],
  ["site_url", "独立站产品链接"], ["ali_url", "阿里产品链接"], ["description", "产品描述（会进介绍草稿，勿写价格/客户）", "textarea"],
  ["verified_by", "核实人"], ["verified_at", "核实日期", "date"], ["conflicts", "来源冲突", "textarea"], ["notes", "内部备注（不公开）", "textarea"]];
async function viewProducts(app) {
  const [list, notes] = await Promise.all([api("/api/products"), api("/api/web-notes")]);
  app.innerHTML = `<div class="card"><h2>产品资料</h2>
    <p class="note">只有标为“已核实”的成分、普通/定制起订量、尺码、样品条件、时间会进入草稿和公开导出；其余一律显示待核。普通起订量和定制起订量分开记，不互相代替。改动事实会留历史，引用该产品的草稿会被标记“需重新核对”。</p>
    <table><tr><th>名称</th><th>人群</th><th>成分</th><th>普通起订量</th><th>定制起订量</th><th>尺码</th><th>样品</th><th>时间</th><th>素材授权</th><th></th></tr>
    ${list.map((p) => `<tr><td>${esc(p.name)}${synth(p.is_synthetic)}<div class="note">${esc(p.code || "")}</div></td><td>${esc(p.category || "")}</td>
      <td>${esc(p.material || "—")} ${tag(p.material_status)}</td><td>${esc(p.moq || "—")} ${tag(p.moq_status)}</td><td>${esc(p.moq_custom || "—")} ${tag(p.moq_custom_status)}</td>
      <td>${esc(p.sizes || "—")} ${tag(p.sizes_status)}</td>
      <td>${esc(p.sample_terms || "—")} ${tag(p.sample_status)}</td><td>${esc(p.lead_time || "—")} ${tag(p.lead_status)}</td><td>${tag(p.asset_license_status)}</td>
      <td style="white-space:nowrap"><button class="s" onclick="editProduct(${p.id})">编辑</button> <button class="s" onclick="productHistory(${p.id})">修改记录</button> <button class="s" onclick="productDraft(${p.id})">介绍草稿</button></td></tr>`).join("") || '<tr><td colspan="10" class="empty">还没有产品。真实候选款的事实待补，请按资料卡逐项录入。</td></tr>'}
    </table>
    <div class="row"><button class="b" onclick="editProduct()">新增产品</button><button class="s" onclick="exportPublic()">公开产品导出（预览）</button></div>
    <div id="pform"></div><div id="pout"></div></div>
  <div class="card"><h2>网页只读建议</h2>
    <p class="note">只读查看正式站或资料页面后，记下问题和建议；工具不改网站。网页或生成的文案不能反过来当作产品事实的依据。</p>
    <table><tr><th>页面</th><th>读取日期/版本</th><th>问题</th><th>影响</th><th>建议</th><th>优先级</th><th>状态</th><th></th></tr>
    ${notes.map((w) => `<tr><td>${esc(w.page)}<div class="note">${esc(w.environment || "")}${w.product_name ? " · " + esc(w.product_name) : ""}</div></td><td>${esc(w.read_at)}<div class="note">${esc(w.page_version || "")}</div></td>
      <td>${esc(w.issue)}</td><td>${esc(w.impact || "")}</td><td>${esc(w.suggestion || "")}</td><td>${esc(w.priority)}</td><td>${tag(w.status)}</td>
      <td><button class="s" onclick="editWeb(${w.id})">编辑</button></td></tr>`).join("") || '<tr><td colspan="8" class="empty">暂无</td></tr>'}
    </table>
    <div class="row"><button class="s" onclick="editWeb()">新增网页建议</button></div><div id="wform"></div></div>`;
  window._plist = list;
  window._wlist = notes;
}
function editProduct(id) {
  const p = id ? window._plist.find((x) => x.id === id) : {};
  $("#pform").innerHTML = `<div class="card"><h2>${id ? "编辑产品" : "新增产品"}</h2>${form(P_FIELDS(), p)}
    <div class="row"><button class="b" id="psave">保存</button><button class="s" onclick="$('#pform').innerHTML=''">取消</button></div></div>`;
  $("#psave").onclick = () => run(async () => { await api(id ? "/api/products/" + id : "/api/products", id ? "PUT" : "POST", { ...readForm($("#pform")), by: me() }); toast("已保存"); render(); });
}
async function productHistory(id) {
  const h = await api("/api/products/" + id + "/history");
  $("#pout").innerHTML = `<div class="card"><h2>修改记录</h2><table><tr><th>时间</th><th>字段</th><th>旧值</th><th>新值</th><th>修改人</th></tr>
    ${h.map((x) => `<tr><td class="note">${esc((x.changed_at || "").slice(0, 16).replace("T", " "))}</td><td>${esc(x.field)}</td><td>${esc(x.old_value)}</td><td>${esc(x.new_value)}</td><td>${esc(x.changed_by)}</td></tr>`).join("") || '<tr><td colspan="5" class="empty">还没有修改</td></tr>'}</table></div>`;
}
async function productDraft(id) {
  await run(async () => { const r = await api("/api/drafts", "POST", { kind: "产品介绍", product_ids: [id], by: me() }); await reloadLoose(r.id, "#pout"); });
}
async function exportPublic() {
  const out = await api("/api/products/export");
  $("#pout").innerHTML = `<div class="card"><h2>公开产品导出预览</h2><p class="note">只来自产品表；客户原文、报价、成本、设计不会出现在这里。疑似邮箱、电话、价格、成本、客户名称会被拦截并记入异常记录。复制前请再核一遍。</p><pre class="draft">${esc(JSON.stringify(out, null, 2))}</pre></div>`;
}
function editWeb(id) {
  const w = id ? window._wlist.find((x) => x.id === id) : { read_at: today(), environment: "正式站", priority: "中", status: "事实待核" };
  const prods = [["", "（不关联产品）"], ...window._plist.map((p) => [String(p.id), p.name])];
  $("#wform").innerHTML = `<div class="card"><h2>${id ? "编辑网页建议" : "新增网页建议"}</h2>
    ${form([["page", "页面地址或文件*"], ["environment", "环境", "select", META.web_env], ["read_at", "读取日期*", "date"], ["page_version", "页面版本/快照"],
      ["priority", "优先级", "select", META.web_priority], ["status", "状态", "select", META.web_status],
      ["issue", "具体问题/原文*", "textarea"], ["impact", "业务影响", "textarea"], ["suggestion", "建议", "textarea"]], w)}
    <label>关联产品</label><select name="product_id">${prods.map(([v, t]) => `<option value="${v}" ${String(w.product_id || "") === v ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>
    <div class="row"><button class="b" id="wsave">保存</button><button class="s" onclick="$('#wform').innerHTML=''">取消</button></div></div>`;
  $("#wsave").onclick = () => run(async () => { await api(id ? "/api/web-notes/" + id : "/api/web-notes", id ? "PUT" : "POST", { ...readForm($("#wform")), created_by: me() }); toast("已保存"); render(); });
}

// ------------------------------------------------------------ 买家线索
const C_FIELDS = () => [["name", "公司名称*"], ["website", "官网"], ["region", "地区/国家（不知道注册地就写待核）"], ["buyer_type", "商业类型（品牌商/批发商/零售商…）"], ["contact_channel", "公司公开联系方式"],
  ["source", "来源*（名单/网站/展会…）"], ["source_type", "客户来源类型", "select", ["", ...META.source_types]], ["checked_at", "核查日期", "date"], ["owner", "负责人", "select", META.owners], ["status", "线索状态", "select", META.company_status],
  ["stage", "客户阶段", "select", META.stages], ["intent", "采购意向", "select", META.intents],
  ["categories", "采购品类（顿号分隔" + (window._cats && window._cats.length ? "，可选：" + window._cats.join("、") : "") + "）"], ["groups_text", "客群（顿号分隔，如：2026春季重点）"],
  ["match_reason", "匹配依据（为什么值得联系）", "textarea"], ["notes", "备注", "textarea"]];
const B_FIELDS = [["name", "画像名称*（如：英国婴童自有品牌）"], ["products_focus", "主推产品及采购用途"], ["market", "拟选市场"], ["buyer_type", "买家类型"],
  ["sample_sites", "官网样例", "textarea"], ["match_rules", "匹配说明", "textarea"], ["exclude_rules", "排除说明", "textarea"], ["notes", "备注", "textarea"]];
let CQ = { q: "", stage: "", follow: "", intent: "", owner: "", source: "", group: "", trashed: false };
async function viewCompanies(app) {
  const [list, profiles, cats, black] = await Promise.all([api("/api/companies" + (CQ.trashed ? "?trashed=1" : "")), api("/api/profiles"), api("/api/categories"), api("/api/blacklist")]);
  window._clist = list;
  window._blist = profiles;
  window._cats = cats;
  const has = (s, x) => String(s || "").toLowerCase().includes(String(x).toLowerCase());
  const shown = list.filter((c) => (!CQ.q || [c.name, c.website, c.contact_channel, c.region, c.notes].some((f) => has(f, CQ.q)))
    && (!CQ.stage || (c.stage || "未标记") === CQ.stage) && (!CQ.follow || c.follow_status === CQ.follow) && (!CQ.intent || (c.intent || "未设置") === CQ.intent)
    && (!CQ.owner || c.owner === CQ.owner) && (!CQ.source || c.source_type === CQ.source) && (!CQ.group || has(c.groups_text, CQ.group)));
  const sel = (id, list2, v, all) => `<select id="${id}" style="width:auto">${opts([["", all], ...list2.map((x) => [x, x])], v)}</select>`;
  const tagsOf = (c) => { try { return JSON.parse(c.follow_tags || "[]"); } catch (e) { return []; } };
  app.innerHTML = `<div class="card"><h2>买家线索 / 客户列表${CQ.trashed ? "（回收站）" : ""}</h2>
    <p class="note">来源、核查日期、匹配依据是必要字段；不知道就留空。官网或联系方式相同会提示核对，不自动合并。标为“不适合/停止联系”后，不能再排待办或生成外发草稿。阿里、独立站的客户请用“粘贴导入”。</p>
    <div class="row"><input id="cq" placeholder="搜公司、官网、邮箱、国家、备注" value="${esc(CQ.q)}" style="width:220px">
      ${sel("cst", META.stages, CQ.stage, "全部阶段")} ${sel("cfo", META.follow_status, CQ.follow, "全部跟进状态")} ${sel("cin", META.intents, CQ.intent, "全部意向")}
      ${sel("cow", META.owners, CQ.owner, "全部负责人")} ${sel("cso", META.source_types, CQ.source, "全部来源")}
      <input id="cgr" placeholder="客群" value="${esc(CQ.group)}" style="width:100px">
      <label style="display:inline;margin:0"><input type="checkbox" id="ctr" ${CQ.trashed ? "checked" : ""} style="width:auto"> 看回收站</label>
      <button class="s" id="cgo">筛选</button><span class="note">共 ${shown.length} 家</span></div>
    <div class="row" id="cbatch"><span class="note">勾选后批量：</span>
      <select id="bst" style="width:auto">${opts([["", "改阶段…"], ...META.stages.map((x) => [x, x])], "")}</select>
      <select id="bin" style="width:auto">${opts([["", "改意向…"], ...META.intents.map((x) => [x, x])], "")}</select>
      <select id="bow" style="width:auto">${opts([["", "转给…"], ...META.owners.map((x) => [x, x])], "")}</select>
      <input id="bgr" placeholder="加入客群（覆盖）" style="width:140px">
      <button class="s" id="bgo">应用</button>
      <button class="s" id="btr">${CQ.trashed ? "移出回收站" : "移入回收站"}</button></div>
    <table><tr><th><input type="checkbox" id="call" style="width:auto"></th><th>公司</th><th>阶段 / 意向</th><th>跟进状态</th><th>小记时间</th><th>品类 / 客群</th><th>地区 / 类型</th><th>来源</th><th>状态</th><th>负责人</th><th></th></tr>
    ${shown.map((c) => `<tr><td><input type="checkbox" class="csel" value="${c.id}" style="width:auto"></td>
      <td>${c.pinned ? "📌 " : ""}<a onclick="nav('companies',${c.id})">${esc(c.name)}</a>${synth(c.is_synthetic)}<div class="note">${esc(c.website || "")}</div></td>
      <td>${tag(c.stage || "未标记")}<div class="note">意向 ${esc(c.intent || "未设置")}</div></td>
      <td>${c.follow_status ? tag(c.follow_status) : ""}<div class="note">${tagsOf(c).map(esc).join("、")}</div></td>
      <td class="note">${esc((c.last_note_at || "").slice(0, 10))}</td>
      <td>${esc(c.categories || "")}<div class="note">${esc(c.groups_text || "")}</div></td>
      <td>${esc(c.region || "")}<div class="note">${esc(c.buyer_type || "")}</div></td>
      <td>${esc(c.source_type || "")}<div class="note">${esc(c.source || "")}</div></td><td>${tag(c.status)}</td><td>${esc(c.owner || "")}</td>
      <td style="white-space:nowrap"><button class="s" onclick="editCompany(${c.id})">编辑</button> <button class="s" onclick="pinCompany(${c.id},${c.pinned ? 0 : 1})">${c.pinned ? "取消钉住" : "钉住"}</button> <button class="s" onclick="newInquiry(${c.id})">新采购事项</button> <button class="s" onclick="outreach(${c.id})">选品写开发信</button></td></tr>`).join("") || '<tr><td colspan="11" class="empty">没有符合条件的公司</td></tr>'}
    </table>
    <div class="row"><button class="b" onclick="editCompany()">新增公司</button><button class="s" onclick="importBox()">导入名单（CSV）</button><button class="s" onclick="nav('imports')">粘贴导入（阿里/独立站/邮件）</button></div>
    <div id="cform"></div></div>
  <div class="two"><div class="card"><h2>采购品类</h2><p class="note">自定义品类标签，编辑公司时可选。</p>
    <div>${cats.map((x) => `<span class="tag">${esc(x)}</span>`).join(" ") || '<span class="note">还没有</span>'}</div>
    <div class="row"><input id="ncat" placeholder="如：婴儿开衫" style="width:180px"><button class="s" id="addcat">添加</button></div></div>
  <div class="card"><h2>黑名单（只提示，不自动删除）</h2>
    <table>${black.map((b) => `<tr><td>${esc(b.kind)}</td><td>${esc(b.value)}</td><td class="note">${esc(b.reason || "")}</td><td><button class="s" onclick="delBlack(${b.id})">移出</button></td></tr>`).join("") || '<tr><td class="empty">还没有</td></tr>'}</table>
    <div class="row"><select id="bk" style="width:auto">${opts(META.black_kinds)}</select><input id="bv" placeholder="邮箱 / 域名 / 国家" style="width:160px"><input id="br" placeholder="原因" style="width:120px"><button class="s" id="addblack">加入</button></div></div></div>
  <div class="card"><h2>买家画像</h2><p class="note">画像供人工找线索和写草稿参考，不能据此自动认定客户资格或采购意向。</p>
    <table><tr><th>画像</th><th>主推产品/用途</th><th>市场</th><th>买家类型</th><th>匹配 / 排除</th><th>关联公司</th><th></th></tr>
    ${profiles.map((b) => `<tr><td>${esc(b.name)}${synth(b.is_synthetic)}</td><td>${esc(b.products_focus || "")}</td><td>${esc(b.market || "")}</td><td>${esc(b.buyer_type || "")}</td>
      <td>${esc(b.match_rules || "")}<div class="note">排除：${esc(b.exclude_rules || "—")}</div></td><td>${b.company_count}</td><td><button class="s" onclick="editProfile(${b.id})">编辑</button></td></tr>`).join("") || '<tr><td colspan="7" class="empty">还没有画像</td></tr>'}
    </table><div class="row"><button class="s" onclick="editProfile()">新增画像</button></div><div id="bform"></div></div>`;
  $("#cgo").onclick = () => { CQ = { q: $("#cq").value, stage: $("#cst").value, follow: $("#cfo").value, intent: $("#cin").value, owner: $("#cow").value, source: $("#cso").value, group: $("#cgr").value, trashed: $("#ctr").checked }; render(); };
  $("#call").onchange = (e) => document.querySelectorAll(".csel").forEach((x) => (x.checked = e.target.checked));
  const ids = () => [...document.querySelectorAll(".csel:checked")].map((x) => +x.value);
  const batch = (body) => run(async () => { const sel2 = ids(); if (!sel2.length) return toast("请先勾选公司"); const r = await api("/api/companies/batch", "POST", { ids: sel2, by: me(), ...body }); toast("已更新 " + r.count + " 家"); render(); });
  $("#bgo").onclick = () => { const b = {}; if ($("#bst").value) b.stage = $("#bst").value; if ($("#bin").value) b.intent = $("#bin").value; if ($("#bow").value) b.owner = $("#bow").value; if ($("#bgr").value.trim()) b.groups_text = $("#bgr").value.trim(); if (!Object.keys(b).length) return toast("请选择要改的内容"); batch(b); };
  $("#btr").onclick = () => batch({ trashed: CQ.trashed ? 0 : 1 });
  $("#addcat").onclick = () => run(async () => { await api("/api/categories", "POST", { name: $("#ncat").value }); render(); });
  $("#addblack").onclick = () => run(async () => { await api("/api/blacklist", "POST", { kind: $("#bk").value, value: $("#bv").value, reason: $("#br").value, by: me() }); render(); });
}
async function pinCompany(id, v) { await run(async () => { await api("/api/companies/" + id, "PUT", { pinned: v, force: true }); render(); }); }
async function delBlack(id) { await run(async () => { await api("/api/blacklist/" + id + "/delete", "POST", {}); render(); }); }
async function viewCompany(app, id) {
  const d = await api("/api/companies/" + id);
  const c = d.company;
  const tagsOf = (s) => { try { return JSON.parse(s || "[]"); } catch (e) { return []; } };
  app.innerHTML = `<div class="card"><h2>${c.pinned ? "📌 " : ""}${esc(c.name)}${synth(c.is_synthetic)}</h2>
    <div class="row"><a onclick="nav('companies')">← 返回列表</a> <button class="s" onclick="nav('companies');setTimeout(()=>editCompany(${c.id}),300)">编辑</button></div>
    ${d.blacklist_hits.length ? `<div class="badbox">黑名单提示：${d.blacklist_hits.map(esc).join("；")}</div>` : ""}
    ${c.status === "不适合/停止联系" ? '<div class="badbox">已标为不适合/停止联系</div>' : ""}
    <div class="grid">${[["负责人", c.owner], ["客户阶段", c.stage], ["采购意向", c.intent], ["跟进状态", c.follow_status], ["采购品类", c.categories], ["客群", c.groups_text],
      ["客户来源", c.source_type], ["来源记录", c.source], ["国家/地区", c.region], ["商业类型", c.buyer_type], ["官网", c.website], ["线索状态", c.status], ["建档", (c.created_at || "").slice(0, 10)], ["最近小记", (c.last_note_at || "").slice(0, 16).replace("T", " ")]]
      .map(([k, v]) => `<div><label>${k}</label>${esc(v || "—")}</div>`).join("")}</div></div>
  <div class="two"><div class="card"><h2>跟进小记</h2><p class="note">内部记录跟进到哪一步，不等于已经联系客户（联系请在采购事项里“记录人工联系”）。</p>
    <label>状态</label><select id="fs">${opts([["", "（不改）"], ...META.follow_status.map((x) => [x, x])], c.follow_status || "")}</select>
    <label>子标签</label><div>${META.follow_tags.map((x) => `<label style="display:inline-block;margin:2px 8px 2px 0;color:inherit"><input type="checkbox" class="ft" value="${esc(x)}" ${tagsOf(c.follow_tags).includes(x) ? "checked" : ""} style="width:auto"> ${esc(x)}</label>`).join("")}</div>
    <label>内容（最多 1000 字）</label><textarea id="ftx" maxlength="1000"></textarea>
    <div class="row"><button class="b" id="fsave">提交小记</button></div>
    <h3>历史小记</h3>${d.notes.map((n) => `<div class="msg">${n.status ? tag(n.status) : ""} ${tagsOf(n.tags).map((x) => `<span class="tag">${esc(x)}</span>`).join(" ")} <span class="note">${esc((n.created_at || "").slice(0, 16).replace("T", " "))} · ${esc(n.created_by)}</span>${n.text ? "<div>" + esc(n.text) + "</div>" : ""}</div>`).join("") || '<div class="note">还没有</div>'}
  </div><div>
  <div class="card"><h2>采购事项</h2>${d.inquiries.map((i) => `<div><a onclick="nav('inquiries',${i.id})">${esc(i.title)}</a> ${tag(i.status)} ${i.is_spam ? tag("垃圾") : ""} <span class="note">${esc(i.source_type || "")} · ${esc(i.owner)}</span></div>`).join("") || '<div class="note">还没有</div>'}
    <div class="row"><button class="s" onclick="nav('companies');setTimeout(()=>newInquiry(${c.id}),300)">新采购事项</button></div></div>
  <div class="card"><h2>人工联系记录</h2>${d.contacts.map((l) => `<div class="note">${esc(l.contacted_at)} ${esc(l.channel)} ${esc(l.result || "")}</div>`).join("") || '<div class="note">还没有</div>'}</div>
  <div class="card"><h2>负责人流转</h2>${d.owner_log.map((o) => `<div class="note">${esc((o.changed_at || "").slice(0, 16).replace("T", " "))} ${esc(o.from_owner || "（空）")} → ${esc(o.to_owner)} · ${esc(o.reason)} · ${esc(o.changed_by)}</div>`).join("") || '<div class="note">没有变更</div>'}</div>
  <div id="pplbox"></div></div></div>`;
  $("#fsave").onclick = () => run(async () => {
    await api("/api/follow-notes", "POST", { company_id: id, status: $("#fs").value, tags: [...document.querySelectorAll(".ft:checked")].map((x) => x.value), text: $("#ftx").value, by: me() });
    toast("已记录"); viewCompany(app, id);
  });
  peopleBox(id, "#pplbox");
}
function editProfile(id) {
  const b = id ? window._blist.find((x) => x.id === id) : {};
  $("#bform").innerHTML = `<div class="card"><h2>${id ? "编辑画像" : "新增画像"}</h2>${form(B_FIELDS, b)}
    <div class="row"><button class="b" id="bsave">保存</button><button class="s" onclick="$('#bform').innerHTML=''">取消</button></div></div>`;
  $("#bsave").onclick = () => run(async () => { await api(id ? "/api/profiles/" + id : "/api/profiles", id ? "PUT" : "POST", readForm($("#bform"))); toast("已保存"); render(); });
}
function dupHtml(d) { return `<div class="warnbox">可能重复，请先核对：<ul>${d.map((x) => `<li>${esc(x.name)} ${esc(x.website || "")}（${esc(x.reason)}）</li>`).join("")}</ul></div>`; }
function editCompany(id) {
  const c = id ? window._clist.find((x) => x.id === id) : { checked_at: today(), owner: me() };
  const profs = [["", "（不选）"], ...window._blist.map((b) => [String(b.id), b.name])];
  $("#cform").innerHTML = `<div class="card"><h2>${id ? "编辑公司" : "新增公司"}</h2>${form(C_FIELDS(), c)}
    <label>买家画像</label><select name="profile_id">${profs.map(([v, t]) => `<option value="${v}" ${String(c.profile_id || "") === v ? "selected" : ""}>${esc(t)}</option>`).join("")}</select><div id="cdup"></div>
    <div class="row"><button class="b" id="csave">保存</button><button class="s" onclick="$('#cform').innerHTML=''">取消</button></div></div>`;
  const save = (force) => run(async () => {
    try { await api(id ? "/api/companies/" + id : "/api/companies", id ? "PUT" : "POST", { ...readForm($("#cform")), force, by: me() }); toast("已保存"); render(); }
    catch (e) { if (!e.dups) throw e; $("#cdup").innerHTML = dupHtml(e.dups) + '<button class="s" id="cforce">已核对，确实是另一家公司，仍然保存</button>'; $("#cforce").onclick = () => save(true); }
  });
  $("#csave").onclick = () => save(false);
}
const PEOPLE_FIELDS = [["name", "姓名（不知道留空）"], ["title", "岗位"], ["channel", "联系渠道（邮箱等）"], ["source", "来源*"], ["checked_at", "核查日期", "date"], ["notes", "备注"]];
async function peopleBox(cid, target = "#cform") {
  const list = await api("/api/people?company_id=" + cid);
  $(target).innerHTML = `<div class="card"><h2>联系人</h2>
    <p class="note">一家公司可以有多个联系人。标为“停止联系”的联系人不能作为草稿收件人。</p>
    <table><tr><th>姓名</th><th>岗位</th><th>渠道</th><th>来源 / 核查</th><th>状态</th><th></th></tr>
    ${list.map((p) => `<tr><td>${esc(p.name || "（未知）")}${synth(p.is_synthetic)}</td><td>${esc(p.title || "")}</td><td>${esc(p.channel || "")}</td><td>${esc(p.source || "")}<div class="note">${esc(p.checked_at || "")}</div></td>
      <td>${p.stopped ? tag("已停止联系") : tag("可联系")}</td><td><button class="s" onclick="personStop(${p.id},${p.stopped ? 0 : 1},${cid},'${target}')">${p.stopped ? "恢复联系" : "停止联系"}</button></td></tr>`).join("") || '<tr><td colspan="6" class="empty">还没有联系人</td></tr>'}</table>
    <div id="pplf">${form(PEOPLE_FIELDS, { checked_at: today() })}</div>
    <div class="row"><button class="s" id="ppladd">新增联系人</button></div></div>`;
  $("#ppladd").onclick = () => run(async () => { await api("/api/people", "POST", { ...readForm($("#pplf")), company_id: cid }); toast("已新增"); target === "#cform" ? peopleBox(cid, target) : render(); });
}
async function personStop(pid, stopped, cid, target) {
  await run(async () => { await api("/api/people/" + pid, "PUT", { stopped }); target === "#cform" ? peopleBox(cid, target) : render(); });
}
function importBox() {
  $("#cform").innerHTML = `<div class="card"><h2>导入名单（CSV）</h2><p class="note">第一行为表头，可用：公司名称、官网、地区、采购商类型、联系方式、来源、核查日期、匹配依据、负责人、备注、联系人、职位。每行都要有来源：表里没有来源列时，填下面的“本批来源”。先预检，再勾选导入。</p>
    <textarea id="csv" placeholder="公司名称,官网,地区,来源&#10;..."></textarea>
    <label>本批来源（表里缺来源的行用它，如：2026-10 展会名单）</label><input id="bsrc">
    <div class="row"><button class="b" id="pre">预检</button></div><div id="preout"></div></div>`;
  $("#pre").onclick = () => run(async () => {
    const res = await api("/api/companies/import-preview", "POST", { csv: $("#csv").value });
    const hard = (r) => r.problems.filter((p) => p !== "缺来源");
    $("#preout").innerHTML = `<table><tr><th>导入</th><th>公司</th><th>官网</th><th>来源</th><th>检查</th></tr>${res.map((r) => `<tr><td><input type="checkbox" data-i="${r.row}" ${r.duplicates.length || hard(r).length ? "" : "checked"} ${hard(r).length ? "disabled" : ""} style="width:auto"></td>
      <td>${esc(r.data.name || "")}</td><td>${esc(r.data.website || "")}</td><td>${esc(r.data.source || "（用本批来源）")}</td>
      <td>${r.problems.map((p) => `<span class="tag ${p === "缺来源" ? "warn" : "bad"}">${esc(p)}</span>`).join("")}${r.duplicates.map((d) => `<span class="tag warn">疑似重复：${esc(d.name)}（${esc(d.reason)}）</span>`).join(" ")}</td></tr>`).join("")}</table>
      <div class="row"><button class="b" id="doimp">导入勾选的行</button><span class="note">疑似重复默认不勾选，核对后再决定。</span></div>`;
    $("#doimp").onclick = () => run(async () => {
      const recs = [...document.querySelectorAll("#preout input:checked")].map((i) => res[+i.dataset.i].data);
      const r = await api("/api/companies/import", "POST", { records: recs, default_source: $("#bsrc").value }); toast("已导入 " + r.ids.length + " 家"); render();
    });
  });
}
async function newInquiry(companyId) {
  const products = await api("/api/products");
  $("#cform").innerHTML = `<div class="card"><h2>新采购事项</h2>
    <p class="note">同一公司的不同采购需求请分开建事项；新消息加在对应事项里，不覆盖旧要求。</p>
    ${form([["title", "事项名称（如：儿童棉毛衣 2027 春）"], ["owner", "负责人", "select", META.owners], ["channel", "渠道（邮箱/Alibaba/WhatsApp…）"], ["received_at", "收到日期", "date"], ["raw_text", "客户原文（原样粘贴）", "textarea"]], { owner: me(), received_at: today() })}
    <label>相关产品</label><select id="nprods" multiple size="4">${products.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("")}</select>
    <div class="row"><button class="b" id="nsave">建立并整理需求</button></div></div>`;
  $("#nsave").onclick = () => run(async () => {
    const f = readForm($("#cform"));
    f.company_id = companyId; f.product_ids = [...$("#nprods").selectedOptions].map((o) => +o.value);
    const r = await api("/api/inquiries", "POST", f); nav("inquiries", r.id);
  });
}
async function outreach(cid) {
  await run(async () => {
    const box = $("#cform");
    const company = window._clist.find((c) => c.id === cid);
    const [products, drafts] = await Promise.all([api("/api/products"), api("/api/drafts")]);
    if (!box.isConnected) return;
    const latest = new Map();
    for (const draft of drafts) {
      if (draft.kind !== "开发信" || draft.company_id !== cid) continue;
      const root = draft.parent_id || draft.id;
      if (!latest.has(root)) latest.set(root, draft);
    }
    box.innerHTML = `<div class="card"><h2>选品写开发信 · ${esc(company?.name || "")}</h2>
      <label for="outreach-product-query">查找产品（名称、款号或类别）</label>
      <input id="outreach-product-query" type="search">
      <div id="outreach-products" style="max-height:240px;overflow:auto">${products.map((p) => `<label>
        <input type="checkbox" style="width:auto" value="${esc(p.id)}">
        ${esc([p.name, p.code, p.category].filter(Boolean).join(" / "))}${synth(p.is_synthetic)}
      </label>`).join("")}</div>
      <p id="outreach-no-products" class="note" ${products.length ? "hidden" : ""}>没有匹配产品</p>
      <p class="note">可勾选多款。留空会生成通用开发信。生成后打开待审邮件预览。</p>
      <div class="row"><button type="button" class="b" id="outreach-create">生成并预览</button></div>
      ${latest.size ? `<h3>已有开发信</h3>
        ${[...latest.values()].map((d) => `<div class="row">草稿 #${d.id} · v${d.version} ${tag(d.status)}
          <button type="button" class="s" data-outreach-draft="${d.id}">预览这封邮件</button>
        </div>`).join("")}` : ""}</div>`;
    for (const button of box.querySelectorAll("[data-outreach-draft]")) {
      button.onclick = () => run(async () => {
        const current = await reloadLoose(Number(button.dataset.outreachDraft), "#cform");
        if (current) previewDraft(current.id, current.version);
      });
    }
    const choices = [...$("#outreach-products", box).querySelectorAll("label")];
    const query = $("#outreach-product-query", box);
    query.oninput = () => {
      const term = query.value.trim().toLowerCase();
      for (const row of choices) row.hidden = !row.textContent.toLowerCase().includes(term);
      $("#outreach-no-products", box).hidden = choices.some((row) => !row.hidden);
    };
    $("#outreach-create", box).onclick = (event) => run(async () => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        const productIds = choices.map((row) => $("input", row)).filter((input) => input.checked).map((input) => Number(input.value));
        const r = await api("/api/drafts", "POST", { kind: "开发信", company_id: cid, product_ids: productIds, by: me() });
        if (!button.isConnected) return;
        const current = await reloadLoose(r.id, "#cform");
        if (current) previewDraft(current.id, current.version);
      } finally {
        button.disabled = false;
      }
    });
    box.scrollIntoView({ block: "nearest" });
    query.focus({ preventScroll: true });
  });
}
async function showLooseDraft(d, sel) {
  const box = $(sel);
  const people = d.company_id ? await api("/api/people?company_id=" + d.company_id) : [];
  const all = await api("/api/drafts");
  if (!box?.isConnected) return;
  const root = d.parent_id || d.id;
  const versions = all.filter((x) => (x.parent_id || x.id) === root);
  box.innerHTML = `<div class="card"><h2>${esc(d.kind)}草稿</h2>${draftBlock(versions, people, sel)}
    ${d.kind === "开发信" ? `<h3>人工发送后记录</h3><div id="lct">${form([["contacted_at", "实际联系时间", "datetime-local"], ["channel", "实际渠道"], ["result", "结果"], ["result_basis", "结果依据（如发件箱截图位置）"]], { channel: "独立站邮件系统" })}</div>
      <div class="row"><button class="s" id="laddct">记录我已用“可使用”版本人工发送</button></div>` : ""}</div>`;
  if (d.kind === "开发信") $("#laddct").onclick = () => run(async () => {
    const vs = all.filter((x) => (x.parent_id || x.id) === root && x.status === "可使用").sort((a, b) => b.version - a.version);
    if (!vs.length) throw new Error("还没有审为“可使用”的版本，不能记为已发送");
    await api("/api/contacts", "POST", { ...readForm($("#lct")), company_id: d.company_id, draft_id: vs[0].id, recorded_by: me() });
    toast("已记录。请安排下一行动。");
  });
  return versions[0];
}
async function reloadLoose(did, sel) {
  const box = $(sel);
  const all = await api("/api/drafts");
  const draft = all.find((x) => x.id === did);
  if (draft && box?.isConnected) return showLooseDraft(draft, sel);
}

// ------------------------------------------------------------ 客户需求与草稿
async function viewInquiries(app) {
  const list = await api("/api/inquiries");
  app.innerHTML = `<div class="card"><h2>客户需求与草稿</h2>
    <p class="note">新咨询：先到“买家线索”查找或新增公司，再点“新采购事项”。</p>
    <table><tr><th>公司</th><th>事项</th><th>状态</th><th>负责人</th><th>人工联系</th><th>更新</th></tr>
    ${list.map((i) => `<tr class="click" onclick="nav('inquiries',${i.id})"><td>${esc(i.company_name)}${synth(i.is_synthetic)}</td><td>${esc(i.title)}${i.is_spam ? " " + tag("垃圾") : ""}<div class="note">${esc(i.source_type || "")}</div></td><td>${tag(i.status)}</td><td>${esc(i.owner)}</td>
      <td>${i.contact_count ? `<span class="tag ok">已记录 ${i.contact_count} 次</span>` : '<span class="tag">未记录</span>'}</td><td class="note">${esc((i.updated_at || "").slice(0, 16).replace("T", " "))}</td></tr>`).join("") || '<tr><td colspan="6" class="empty">还没有采购事项</td></tr>'}
    </table></div>`;
}
function highlight(text, marks, focus) {
  const ms = marks.filter((m) => m.start != null).sort((a, b) => a.start - b.start);
  let out = "", pos = 0;
  for (const m of ms) {
    if (m.start < pos) continue;
    out += esc(text.slice(pos, m.start)) + `<mark class="${focus === m.key ? "focus" : ""}" title="${esc(m.key)}">${esc(text.slice(m.start, m.end))}</mark>`;
    pos = m.end;
  }
  return out + esc(text.slice(pos));
}
async function viewInquiry(app, id, focus) {
  const q = await api("/api/inquiries/" + id);
  const products = await api("/api/products");
  const marksBy = {};
  Object.entries(q.req).forEach(([k, arr]) => { if (k.startsWith("_")) return; arr.forEach((e) => { if (e.msg_id) (marksBy[e.msg_id] = marksBy[e.msg_id] || []).push({ ...e, key: k }); }); });
  const roots = {};
  q.drafts.forEach((d) => { const r = d.parent_id || d.id; (roots[r] = roots[r] || []).push(d); });
  app.innerHTML = `
  <div class="card"><div class="row" style="margin:0"><a onclick="nav('inquiries')">← 全部事项</a>${META.workbench_enabled===true?'<button id="send-workbench">送工作台待核</button>':''}</div>
    <h2 style="margin-top:8px">${esc(q.company.name)}${synth(q.company.is_synthetic)} / ${esc(q.title)} ${tag(q.status)} ${q.contacted ? '<span class="tag ok">已人工联系</span>' : '<span class="tag">尚未记录联系</span>'}</h2>
    ${q.is_synthetic ? '<div class="warnbox">这是合成演练，不是真实客户或采购订单。</div>' : ""}
    ${q.stopped ? '<div class="badbox">该公司已标为“不适合/停止联系”：不能再排待办或生成外发草稿。确需恢复，请到“买家线索”改回“适合跟进”。</div>' : ""}
    <div class="row">状态 <select id="qst" style="width:auto">${opts(META.inquiry_status, q.status)}</select> 负责人 <select id="qown" style="width:auto">${opts(META.owners, q.owner)}</select>
      相关产品 <select id="qprods" multiple size="2" style="width:auto;min-width:200px">${products.map((p) => `<option value="${p.id}" ${q.product_ids.includes(p.id) ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select>
      <button class="s" id="qsave">保存</button></div>
    <p class="note">状态只由人工修改；任务完成、草稿完成都不会自动推进状态。</p>
  </div>
  <div class="two">
    <div>
      <div class="card"><h2>客户原文（只追加，不覆盖）</h2>
        ${q.messages.map((m) => `<div class="note">#${m.id} ${esc(m.direction)} · ${esc(m.channel)} · ${esc(m.received_at || "日期未填")}</div><div class="msg">${highlight(m.raw_text, marksBy[m.id] || [], focus)}</div>`).join("") || '<div class="empty">还没有原文</div>'}
        <h3>追加新消息</h3>${form([["direction", "类型", "select", ["客户来信", "我方内部记录"]], ["channel", "渠道"], ["received_at", "日期", "date"], ["raw_text", "原文（原样粘贴）", "textarea"]], { received_at: today() })}
        <div class="row"><button class="b" id="addmsg">追加并重新整理</button></div>
      </div>
      <div class="card"><h2>单据引用（PRIVATE）</h2>
        <p class="note">只记 PRIVATE 文件的位置、版本、日期和客户反馈；价格等内容以正式单据为准。新版本不覆盖旧版本。</p>
        <p class="note">“准备单”是还在准备、未确认的；“已确认”须写确认人。工具不定价、不排产。</p>
        <table><tr><th>类型</th><th>阶段</th><th>文件</th><th>版本 / 日期</th><th>客户反馈</th><th>阻塞项</th><th></th></tr>
        ${q.documents.map((d) => `<tr><td>${esc(d.kind)}</td><td>${tag(d.stage)}${d.confirmed_by ? `<div class="note">确认：${esc(d.confirmed_by)}</div>` : ""}</td><td>${esc(d.private_ref)}<div>${tag(d.link)}</div></td><td>${esc(d.version)}<div class="note">${esc(d.doc_date)}</div></td><td>${esc(d.customer_feedback)}</td><td>${esc(d.blockers || "")}</td><td>${d.is_current ? '<span class="tag ok">当前</span>' : '<span class="tag">已有新版本</span>'}</td></tr>`).join("") || '<tr><td colspan="7" class="empty">暂无</td></tr>'}</table>
        <div id="docf">${form([["kind", "类型", "select", META.doc_kinds], ["stage", "阶段", "select", META.doc_stages], ["private_ref", "PRIVATE 文件位置/名称"], ["version", "版本"], ["doc_date", "日期", "date"], ["confirmed_by", "确认人（已确认时必填）"], ["customer_feedback", "客户反馈"], ["blockers", "阻塞项/待核"]])}</div>
        <div class="row"><button class="s" id="adddoc">登记单据版本</button></div>
      </div>
    </div>
    <div>
      <div class="card"><h2>需求摘要：客户希望</h2>
        <table><tr><th>项目</th><th>客户希望</th><th>依据</th><th></th></tr>
        ${Object.entries(q.current).map(([k, e]) => `<tr><td>${esc(k)}</td><td>${esc(e.value)}</td><td>${e.msg_id ? `<a onclick="viewInquiry($('#app'),${id},'${esc(k)}')">原文#${e.msg_id}「${esc(e.excerpt)}」</a>` : `<span class="note">${esc(e.source)} ${esc(e.by || "")}</span>`}${q.req[k].length > 1 ? `<div class="note">共 ${q.req[k].length} 条记录，旧值保留</div>` : ""}</td>
          <td><button class="s" onclick="fixReq(${id},'${esc(k)}')">修正</button></td></tr>`).join("") || '<tr><td colspan="4" class="empty">没有提取到要求</td></tr>'}
        </table>
        <div class="row"><button class="s" onclick="fixReq(${id})">补充一项</button> <label style="margin:0"><input type="checkbox" id="sumok" ${q.summary_checked ? "checked" : ""} style="width:auto"> 我已核对摘要与原文一致</label></div>
        ${q.missing.length ? `<h3>缺项（向客户追问）</h3><div class="warnbox">${q.missing.map(esc).join("、")}</div>` : ""}
        ${q.internal_checks.length ? `<h3>内部待核（不能直接承诺）</h3><div class="badbox"><ul style="margin:0;padding-left:18px">${q.internal_checks.map((c) => `<li>${esc(c)}</li>`).join("")}</ul></div>` : ""}
        <h3>公司已确认能提供</h3>
        <table>${Object.entries(q.confirmed).map(([k, e]) => `<tr><td>${esc(k)}</td><td>${esc(e.value)}</td><td class="note">${esc(e.by)} ${esc((e.at || "").slice(0, 10))}</td></tr>`).join("") || '<tr><td class="empty">尚无。只有业务员核实后才填。</td></tr>'}</table>
        <div class="row"><button class="s" onclick="confirmItem(${id})">登记已确认条件</button></div>
      </div>
      <div class="card"><h2>草稿</h2>
        <p class="note">草稿只供复制，工具不发送。填好收件人、核对语言、产品事实、附件和承诺后“另存为新版本”，再“审核通过：可使用”；然后在独立站邮件系统或 Alibaba 自己发送。</p>
        <div class="row"><button class="b" onclick="genDraft(${id},'追问')">生成追问草稿</button><button class="s" onclick="genDraft(${id},'回复')">生成回复草稿</button></div>
        ${Object.values(roots).map((vs) => draftBlock(vs, q.people)).join("") || '<div class="empty">暂无草稿</div>'}
      </div>
      <div class="card"><h2>联系人</h2>
        <table>${q.people.map((p) => `<tr><td>${esc(p.name || "（未知）")}</td><td>${esc(p.title || "")}</td><td>${esc(p.channel || "")}</td><td>${p.stopped ? tag("已停止联系") : ""}</td></tr>`).join("") || '<tr><td class="empty">还没有联系人。客户来信里有姓名或邮箱时可以加上。</td></tr>'}</table>
        <div class="row"><button class="s" onclick="peopleBox(${q.company_id}, '#ppl')">管理联系人</button></div><div id="ppl"></div></div>
      <div class="card"><h2>人工联系记录</h2>
        <table><tr><th>时间</th><th>渠道</th><th>使用草稿</th><th>结果 / 依据</th><th>记录人</th></tr>
        ${q.contacts.map((c) => `<tr><td>${esc(c.contacted_at)}</td><td>${esc(c.channel)}</td><td>${c.draft_id ? "#" + c.draft_id : "—"}</td><td>${esc(c.result)}${c.result_basis ? `<div class="note">依据：${esc(c.result_basis)}</div>` : ""}</td><td>${esc(c.recorded_by)}</td></tr>`).join("") || '<tr><td colspan="5" class="empty">尚无。发送前不要记录；送达、已读不知道就不写。</td></tr>'}</table>
        <div id="ctf">${form([["contacted_at", "实际联系时间", "datetime-local"], ["channel", "实际渠道"],
          ["draft_id", "使用的草稿（只列可使用）", "select", [["", "（不用草稿，如电话）"], ...q.drafts.filter((d) => d.status === "可使用").map((d) => [String(d.id), `${d.kind} #${d.id} v${d.version}`])]],
          ["person_id", "联系人", "select", [["", "（不选）"], ...q.people.map((p) => [String(p.id), (p.name || "未知姓名") + " " + (p.channel || "")])]],
          ["result", "结果/备注"], ["result_basis", "结果依据（如发件箱截图位置）"]], { channel: "独立站邮件系统" })}</div>
        <div class="row"><button class="s" id="addct">记录我已人工联系</button></div>
      </div>
      <div class="card"><h2>待办</h2>${taskTable(q.tasks, false)}
        <div id="tkf">${form([["action", "下一行动"], ["owner", "负责人", "select", META.owners], ["due_date", "计划/检查日期", "date"]], { owner: q.owner })}</div>
        <div class="row"><button class="s" id="addtk">安排下一行动</button></div></div>
    </div>
  </div>`;
  if ($("#send-workbench")) $("#send-workbench").onclick = () => run(async () => {
    const receipt = await api("/api/inquiries/" + id + "/workbench", "POST", {});
    location.assign(receipt.url);
  });
  $("#qsave").onclick = () => run(async () => { await api("/api/inquiries/" + id, "PUT", { status: $("#qst").value, owner: $("#qown").value, product_ids: [...$("#qprods").selectedOptions].map((o) => +o.value) }); toast("已保存"); render(); });
  $("#sumok").onchange = (e) => run(() => api("/api/inquiries/" + id, "PUT", { summary_checked: e.target.checked ? 1 : 0 }));
  $("#addmsg").onclick = () => run(async () => { const f = readForm($("#addmsg").closest(".card")); await api(`/api/inquiries/${id}/messages`, "POST", f); toast("已追加；旧要求保留"); render(); });
  $("#adddoc").onclick = () => run(async () => { await api(`/api/inquiries/${id}/documents`, "POST", readForm($("#docf"))); toast("已登记"); render(); });
  $("#addct").onclick = () => run(async () => { const f = readForm($("#ctf")); f.inquiry_id = id; f.recorded_by = me(); f.draft_id = f.draft_id ? +f.draft_id : null; f.person_id = f.person_id ? +f.person_id : null; await api("/api/contacts", "POST", f); toast("已记录。请安排下一行动。"); render(); });
  $("#addtk").onclick = () => run(async () => { const f = readForm($("#tkf")); f.inquiry_id = id; await api("/api/tasks", "POST", f); toast("已安排"); render(); });
}
function draftBlock(vs, people, looseSel) {
  vs.sort((a, b) => b.version - a.version);
  const d = vs[0];
  const checks = JSON.parse(d.internal_checks || "[]");
  const outbound = ["追问", "回复", "开发信"].includes(d.kind);
  const after = looseSel ? `reloadLoose(NEWID,'${looseSel}')` : "render()";
  const pOpts = [["", "（选择联系人）"], ...people.map((p) => [String(p.id), (p.name || "未知姓名") + " " + (p.channel || "") + (p.stopped ? "【已停止联系】" : "")])];
  const facts = Object.keys(JSON.parse(d.fact_versions || "{}")).length;
  return `<div style="border-top:1px solid var(--line);margin-top:10px;padding-top:8px" id="db${d.id}">
    <div><b>${esc(d.kind)} #${d.id} v${d.version}</b> ${tag(d.status)} <span class="note">${esc(d.created_by)} · ${esc((d.created_at || "").slice(0, 16).replace("T", " "))}${d.reviewed_by ? " · 审核：" + esc(d.reviewed_by) : ""}${facts ? " · 已记录所用产品资料版本" : ""}</span></div>
    ${d.needs_recheck ? `<div class="badbox">需重新核对：${esc(d.recheck_reason)}</div>` : d.recheck_reason && d.status === "待审" ? `<div class="warnbox">${esc(d.recheck_reason)}，需重新审核</div>` : ""}
    ${checks.length ? `<details><summary class="note">内部待核 ${checks.length} 项</summary><ul>${checks.map((c) => `<li>${esc(c)}</li>`).join("")}</ul></details>` : ""}
    ${outbound ? `<div class="grid">
      <div><label>收件联系人</label><select data-m="recipient_contact_id">${pOpts.map(([v, t]) => `<option value="${v}" ${String(d.recipient_contact_id || "") === v ? "selected" : ""}>${esc(t)}</option>`).join("")}</select></div>
      <div><label>或直接写收件人</label><input data-m="recipient_text" value="${esc(d.recipient_text || "")}"></div>
      <div><label>主题</label><input data-m="subject" value="${esc(d.subject || "")}"></div>
      <div><label>语言</label><select data-m="language">${opts(META.languages, d.language || "英语")}</select></div>
      <div style="grid-column:1/-1"><label>附件（文件名和版本）</label><input data-m="attachments" value="${esc(d.attachments || "")}"></div></div>` : ""}
    <textarea id="dt${d.id}" style="min-height:220px">${esc(d.body)}</textarea>
    <div class="row">${outbound ? '<button type="button" class="s" onclick="previewDraft(' + d.id + ', ' + d.version + ')">预览邮件</button>' : ""}<button class="s" onclick="navigator.clipboard.writeText($('#dt${d.id}').value);toast('已复制。在独立站邮件系统或 Alibaba 人工发送后，请回来记录联系。')">复制</button>
      <button class="s" onclick="draftSave(${d.id}, (NEWID) => ${after})">另存为新版本</button>
      ${d.status !== "可使用" ? `<button class="s" onclick="draftSt(${d.id},'可使用', () => ${after.replace("NEWID", d.id)})">审核通过：可使用</button>` : ""}
      <button class="s" onclick="draftSt(${d.id},'需修改', () => ${after.replace("NEWID", d.id)})">需修改</button><button class="s" onclick="draftSt(${d.id},'停用', () => ${after.replace("NEWID", d.id)})">停用</button></div>
    ${vs.length > 1 ? `<details><summary class="note">历史版本 ${vs.length - 1} 个</summary>${vs.slice(1).map((o) => `<div class="note">#${o.id} v${o.version} ${esc(o.status)} ${esc(o.created_by)}${o.recipient_text || o.recipient_contact_id ? " · 收件：" + esc(o.recipient_text || "联系人#" + o.recipient_contact_id) : ""}${o.attachments ? " · 附件：" + esc(o.attachments) : ""}</div><pre class="draft">${esc(o.body)}</pre>`).join("")}</details>` : ""}
  </div>`;
}
function previewDraft(did, version) {
  const box = $("#db" + did);
  const field = (name) => $(`[data-m="${name}"]`, box);
  const contact = field("recipient_contact_id");
  const contactName = contact.value ? contact.selectedOptions[0].textContent : "";
  const rows = [
    ["收件联系人", contactName],
    ["手填收件人", field("recipient_text").value],
    ["主题", field("subject").value],
    ["附件（名称及版本）", field("attachments").value],
  ];
  const dialog = $("#mail-preview");
  $("#mail-preview-version", dialog).textContent = `草稿 #${did} · v${version} · 编辑区当前内容`;
  $("#mail-preview-fields", dialog).innerHTML = rows.map(([name, value]) =>
    `<dt>${name}</dt><dd>${esc(value || "未填写")}</dd>`).join("");
  $("#mail-preview-body", dialog).textContent = $("#dt" + did).value;
  dialog.showModal();
}
async function draftSave(did, then) {
  await run(async () => {
    const box = $("#db" + did);
    const meta = {};
    box.querySelectorAll("[data-m]").forEach((i) => (meta[i.dataset.m] = i.value));
    const r = await api(`/api/drafts/${did}/revise`, "POST", { body: $("#dt" + did).value, by: me(), meta });
    toast("已另存为新版本，旧版保留；新版本需重新审核");
    then(r.id);
  });
}
async function genDraft(iid, kind) { await run(async () => { await api("/api/drafts", "POST", { kind, inquiry_id: iid, by: me() }); render(); }); }
async function draftSt(did, st, then) { await run(async () => { await api(`/api/drafts/${did}/status`, "POST", { status: st, by: me() }); toast("草稿已标为「" + st + "」"); (then || render)(); }); }
async function fixReq(iid, field) {
  field = field || prompt("项目名称（如：颜色、各尺码数量、款式）：");
  if (!field) return;
  const v = prompt(`「${field}」客户希望的内容（人工修正，旧记录保留）：`);
  if (v === null) return;
  await run(async () => { await api(`/api/inquiries/${iid}/requirement`, "POST", { field, value: v, by: me() }); render(); });
}
async function confirmItem(iid) {
  const f = prompt("已确认项目（如：成分、起订量、样品条件）：");
  if (!f) return;
  const v = prompt(`「${f}」公司已核实能提供的内容：`);
  if (!v) return;
  await run(async () => { await api(`/api/inquiries/${iid}/confirmed`, "POST", { field: f, value: v, by: me() }); render(); });
}

// ------------------------------------------------------------ 工作汇总
let SUMQ = { period: "7", scope: "真实", owner: "", start: "", end: "" };
async function viewSummary(app) {
  const p = new URLSearchParams({ scope: SUMQ.scope });
  if (SUMQ.owner) p.set("owner", SUMQ.owner);
  if (SUMQ.period === "week") p.set("week", "1");
  else if (SUMQ.period === "custom") { if (SUMQ.start) p.set("start", SUMQ.start); if (SUMQ.end) p.set("end", SUMQ.end); }
  else p.set("days", SUMQ.period);
  const [s, bk] = await Promise.all([api("/api/summary?" + p), META.current_employee ? null : api("/api/backups")]);
  const link = (i) => `<a onclick="nav('inquiries',${i})">#${i}</a>`;
  const sec = (title, items, fmt) => `<h3>${title}（${items.length}）</h3>${items.length ? `<ul>${items.map((x) => `<li>${fmt(x)}</li>`).join("")}</ul>` : '<div class="note">无</div>'}`;
  const periods = [["1", "今天"], ["7", "最近 7 天"], ["30", "最近 30 天"], ["week", "本周"], ["custom", "自选日期"]];
  app.innerHTML = `<div class="card"><h2>工作汇总</h2>
    <div class="row">时间 <select id="sper" style="width:auto">${opts(periods, SUMQ.period)}</select>
      <span id="scus" style="display:${SUMQ.period === "custom" ? "inline-flex" : "none"};gap:6px;align-items:center"><input type="date" id="sst" value="${esc(SUMQ.start)}" style="width:auto"> 至 <input type="date" id="sen" value="${esc(SUMQ.end)}" style="width:auto"></span>
      数据 <select id="ssc" style="width:auto">${opts([["真实", "真实业务"], ["合成", "合成演练"], ["全部", "全部"]], SUMQ.scope)}</select>
      负责人 <select id="sow" style="width:auto">${opts([["", "全部人"], ...META.owners.map((o) => [o, o])], SUMQ.owner)}</select>
      <button class="s" id="sgo">查看</button></div>
    <p class="note">${esc(s["范围"])}。${esc(s["说明"])}</p>
    ${SUMQ.scope !== "真实" ? '<div class="warnbox">当前包含合成演练数据，不是真实业务。</div>' : ""}
    <table><tr>${Object.keys(s["计数"]).map((k) => `<th>${esc(k)}</th>`).join("")}</tr><tr>${Object.values(s["计数"]).map((v) => `<td style="font-size:18px;font-weight:600">${v}</td>`).join("")}</tr></table>
    <div class="two"><div>${distTable("客户按阶段", s["客户按阶段"])}</div><div>${distTable("客户按来源", s["客户按来源"])}${distTable("客户按国家/地区（前 15）", s["客户按国家/地区"])}</div></div>
    <div class="two"><div>
    ${sec("新增公司", s["新增公司"], (c) => `${esc(c.name)} ${tag(c.status)} <span class="note">${esc(c.source || "")} · ${esc(c.owner || "")}</span>`)}
    ${sec("新增咨询原文", s["新增咨询原文"], (m) => `${esc(m.company_name)} ${link(m.inquiry_id)} <span class="note">${esc(m.channel)} ${esc(m.received_at)}</span>`)}
    ${Object.entries(s["采购事项按状态"]).map(([st, l]) => sec("采购事项 · " + st, l, (i) => `${esc(i.company_name)} / ${esc(i.title)} ${link(i.id)} <span class="note">${esc(i.owner)}</span>`)).join("")}
    </div><div>
    ${sec("逾期任务", s["逾期任务"], (t) => `${esc(t.due_date)} ${esc(t.action)} · ${esc(t.owner)} ${t.inquiry_id ? link(t.inquiry_id) : ""}`)}
    ${sec("等待或失败", s["等待或失败"], (t) => `${tag(t.status)} ${esc(t.action)}：${esc(t.reason)} ${t.inquiry_id ? link(t.inquiry_id) : ""}`)}
    ${sec("缺下一行动的未结束事项", s["缺下一行动的未结束事项"], (i) => `${esc(i.company_name)} / ${esc(i.title)} ${link(i.id)}`)}
    ${sec("草稿（生成或修改）", s["草稿"], (d) => `${esc(d.kind)} v${d.version} ${tag(d.status)} ${d.inquiry_id ? link(d.inquiry_id) : ""}`)}
    ${sec("人工联系记录", s["人工联系记录"], (c) => `${esc(c.contacted_at)} ${esc(c.channel)} ${c.inquiry_id ? link(c.inquiry_id) : ""} ${esc(c.result)}`)}
    ${sec("任务完成", s["任务完成"], (t) => `${esc(t.action)} · ${esc(t.owner)} ${t.inquiry_id ? link(t.inquiry_id) : ""}`)}
    ${sec("当前报价/样品版本", s["当前报价/样品版本"], (d) => `${esc(d.kind)} ${tag(d.stage)} ${esc(d.version)} · ${esc(d.inquiry_title)} ${link(d.inquiry_id)}`)}
    ${sec("引用断链（文件找不到）", s["引用断链"], (d) => `${esc(d.kind)} ${esc(d.private_ref)} · ${link(d.inquiry_id)}`)}
    ${sec("异常记录（不分真实/合成）", s["异常记录（不分真实/合成）"], (e) => `<span class="note">${esc((e.created_at || "").slice(0, 16).replace("T", " "))}</span> ${esc(e.kind)}：${esc(e.detail)}`)}
    </div></div></div>
  ${bk ? `<div class="card"><h2>备份</h2>
    <p class="note">工具每天第一次使用时会自动备份一次，保留最近 30 份，放在 ${esc(bk.dir)}。备份含客户原文，只能放公司自己的盘或 U 盘，不放公开网盘。恢复方法见工具目录里的《备份与恢复说明》。</p>
    <table><tr><th>最近的备份</th><th>大小</th></tr>${bk.backups.map((b) => `<tr><td>${esc(b.name)}</td><td>${Math.ceil(b.size / 1024)} KB</td></tr>`).join("") || '<tr><td colspan="2" class="empty">还没有备份</td></tr>'}</table>
    <div class="row"><button class="s" id="bknow">立即备份</button><button class="s" onclick="backup()">下载内部备份 JSON（含客户原文，勿外发）</button></div></div>` : ""}`;
  $("#sper").onchange = (e) => { $("#scus").style.display = e.target.value === "custom" ? "inline-flex" : "none"; };
  $("#sgo").onclick = () => { SUMQ = { period: $("#sper").value, scope: $("#ssc").value, owner: $("#sow").value, start: $("#sst").value, end: $("#sen").value }; run(() => viewSummary(app)); };
  if (bk) $("#bknow").onclick = () => run(async () => { const r = await api("/api/backups", "POST", {}); toast("已备份：" + r.name); viewSummary(app); });
}
function distTable(title, obj) {
  const e = Object.entries(obj || {});
  return `<h3>${esc(title)}</h3>${e.length ? `<table>${e.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${v}</td></tr>`).join("")}</table>` : '<div class="note">无</div>'}`;
}
async function backup() {
  const data = await api("/api/backup");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
  a.download = "外贸营销工具_内部备份_" + today() + ".json"; a.click();
}

// ------------------------------------------------------------ 粘贴导入（v1.2）
let IQ = { status: "待核" };
let SIG = {};
// 书签按钮：在浏览器里当前页面上点一下，把页面文字和网址送到本工具（只读当前页，不操作账号）
const BOOKMARKLET = "javascript:(function(){var w=window.open('http://127.0.0.1:8765/#imports','jwt_tool');var d={type:'jwt-clip',url:location.href,title:document.title,text:(document.body&&document.body.innerText)||''};var n=0,t=setInterval(function(){try{w.postMessage(d,'*');}catch(e){}if(++n>60)clearInterval(t);},500);window.addEventListener('message',function(e){if(e.data&&e.data.type==='jwt-ack')clearInterval(t);});})();";
function guessKind(url) {
  const u = (url || "").toLowerCase();
  if (/product-detail|\/product|\/p\/|productdetail|offer_detail/.test(u)) $("#ik").value = "产品";
  else if (/alicrm|customer_detail|my_customer|crm/.test(u)) $("#ik").value = "客户";
  else if (/message|feedback|inquiry|rfq|onetalk/.test(u)) $("#ik").value = "询盘";
  $("#is").value = /alibaba\.com|aliexpress|1688\.com/.test(u) ? "阿里国际站" : "其他";
}
function fillClip(d) {
  $("#iu").value = d.url || "";
  $("#it").value = (d.title ? d.title + "\n" : "") + (d.text || "");
  guessKind(d.url);
  toast("已收到页面内容，请核对类型后点“保存并解析”");
  $("#it").scrollIntoView({ behavior: "smooth", block: "center" });
}
window.addEventListener("message", (e) => {
  const d = e.data;
  if (!d || d.type !== "jwt-clip" || typeof d.text !== "string") return;
  try { e.source.postMessage({ type: "jwt-ack" }, "*"); } catch (err) {}
  if (location.hash.startsWith("#imports") && $("#it")) fillClip(d);
  else { window._clip = d; nav("imports"); }
});
function syncImportModelSource(){
  const network=$("#llmSource").value==="network";
  $("#lm").disabled=network;
  $("#localModelLabel").textContent=network?"本地模型（保留）":"本地模型";
  if(network)$("#networkSettings").open=true;
}
async function viewImports(app) {
  const [st, list, sig] = await Promise.all([api("/api/llm"), api("/api/imports?status=" + encodeURIComponent(IQ.status)), META.current_employee ? {} : api("/api/settings")]);
  SIG = sig;
  const models = st.models.map((m) => [m.name, m.name + "（" + m.size_gb + " GB）"]);
  app.innerHTML = `<div class="card"><h2>粘贴导入</h2>
    <p class="note">在自己的浏览器里正常打开阿里国际站或独立站后台的一页（客户详情、询盘、产品），按 Ctrl+A 全选、Ctrl+C 复制，粘贴到下面；也可以把网页另存为 .html 再选文件。工具不登录、不操作任何账号。解析结果是“AI 建议·待核”，核对确认后才入库；产品事实一律记为“来源候选”。</p>
    ${META.current_employee ? '<p class="note">员工入口在本机按规则整理资料，结果由业务员复核。</p>' : `<div class="${(st.source==='network'?st.network?.ready:st.online)?'warnbox':'badbox'}">${st.source==='network'?('网络模型：'+esc(st.network?.model||'未配置')+' · '+(st.network?.ready?'环境凭据已配置，服务待验证':'未配置凭据；失败时只用明确标记的本地规则，不调用其他模型')):('本机模型：'+(st.online?'在线（'+esc(st.host)+'）':'未连接；只用本地规则提取邮箱和网址，请先打开Ollama。'))}
      ${st.hidden_cloud.length ? `<div class="note">本地列表已隐藏 ${st.hidden_cloud.length} 个远程模型；网络服务请显式配置普通API。</div>` : ''}</div>
    <div class="row">来源 <select id="llmSource" style="width:auto">${opts([["local","本地 Ollama"],["network","普通网络API"]],st.source||"local")}</select> <span id="localModelLabel">本地模型</span> <select id="lm" style="width:auto">${models.length ? opts(models, st.model) : opts([[st.model, st.model + "（未找到）"]], st.model)}</select>
      <label style="display:inline;margin:0"><input type="checkbox" id="len" ${st.enabled ? "checked" : ""} style="width:auto"> 使用所选模型</label>
      <button class="s" id="lsave">保存设置</button></div>
    <details id="networkSettings" ${st.source==='network'?'open':''}><summary>普通网络API配置（保留本地配置）</summary><p class="note">选择网络后，本次导入的资料会发送至服务商。Agent / Coding 套餐不能用于本业务；不在此填写真实密钥。</p><div class="grid"><div><label>API基础地址</label><input id="networkBase" value="${esc(st.network?.base_url||'')}" placeholder="https://服务商/v1"></div><div><label>网络模型ID</label><input id="networkModel" value="${esc(st.network?.model||'')}"></div><div><label>密钥环境变量名称</label><input id="networkKeyEnv" value="${esc(st.network?.key_env||'')}" placeholder="MODEL_API_KEY"></div></div><label><input type="checkbox" id="networkAllowed" style="width:auto" ${st.network?.allowed?'checked':''}>允许将本次及后续导入资料发给所选网络服务（可随时切回本地）</label><p class="note">${st.network?.ready?'指定环境凭据已配置，服务效果待验证':'网络凭据未配置或尚未选择网络配置'}</p></details>`}
    <div class="grid" style="margin-top:8px">
      <div><label>导入什么</label><select id="ik">${opts(META.import_kinds)}</select></div>
      <div><label>从哪里复制的</label><select id="is">${opts(META.import_sources)}</select></div>
      <div><label>客户来源类型（可不选）</label><select id="ist">${opts([["", "（按来源自动）"], ...META.source_types.map((x) => [x, x])], "")}</select></div>
      <div><label>页面地址</label><input id="iu" placeholder="https://…"></div></div>
    ${META.current_employee ? "" : `<div class="row"><button class="s" id="ifetch">按网址抓取</button><span class="note">独立站、品牌官网等公开页面可以直接抓；阿里巴巴会拦程序抓取，阿里页面请用右边的书签按钮或复制粘贴。</span></div>`}
    <label>粘贴内容</label><textarea id="it" style="min-height:160px" placeholder="在网页上 Ctrl+A 全选、Ctrl+C 复制，到这里 Ctrl+V 粘贴"></textarea>
    <div class="row"><input type="file" id="if" accept=".html,.htm,.txt,.mhtml" style="width:auto"><button class="b" id="igo">保存并解析</button><span class="note" id="iwait"></span></div></div>
  <div class="card"><h2>导入记录</h2>
    <div class="row"><select id="ifs" style="width:auto">${opts([["待核", "待核"], ["已入库", "已入库"], ["放弃", "放弃"], ["", "全部（最近 200 条）"]], IQ.status)}</select></div>
    <table><tr><th>#</th><th>类型</th><th>来源</th><th>内容开头</th><th>解析</th><th>状态</th><th>时间 / 人</th><th></th></tr>
    ${list.map((x) => `<tr><td>${x.id}</td><td>${esc(x.kind)}</td><td>${esc(x.source)}<div class="note">${esc(x.source_type || "")}</div></td><td class="note">${esc(x.preview)}</td>
      <td class="note">${esc(x.parsed_by || "未解析")}</td><td>${tag(x.status)}${x.target_type ? `<div class="note">${esc(x.target_type)} #${x.target_id}</div>` : ""}</td>
      <td class="note">${esc((x.created_at || "").slice(0, 16).replace("T", " "))} ${esc(x.created_by || "")}</td>
      <td>${x.status === "待核" ? `<button class="s" onclick="reviewImport(${x.id})">核对</button>` : x.target_type === "公司" ? `<a onclick="nav('companies',${x.target_id})">查看</a>` : x.target_type === "采购事项" ? `<a onclick="nav('inquiries',${x.target_id})">查看</a>` : ""}</td></tr>`).join("") || '<tr><td colspan="8" class="empty">没有</td></tr>'}
    </table><div id="irev"></div></div>
  ${META.current_employee ? "" : `<div class="two"><div class="card"><h2>“送入外贸工具”书签按钮</h2>
    <p class="note">只做一次：把下面这个按钮<b>拖到浏览器的书签栏</b>（Chrome/Edge 按 Ctrl+Shift+B 显示书签栏）。以后在阿里巴巴的任何页面（后台客户详情、询盘、产品页）上点一下书签，页面内容和网址就会自动送到这里，你再点“保存并解析”。它只读你正看着的那一页，不会自动翻页或操作账号。</p>
    <p><a class="b" style="display:inline-block;padding:7px 14px;color:#fff;text-decoration:none;border-radius:6px" href="${esc(BOOKMARKLET)}" onclick="toast('请把这个按钮拖到书签栏，不要直接点');return false;">送入外贸工具</a></p>
    <p class="note">本工具要开着（127.0.0.1:8765），浏览器如果拦截了弹窗，点地址栏右侧“允许弹窗”。</p></div>
  <div class="card"><h2>固定联系方式与固定内容</h2>
    <p class="note">会写进开发信、回复、追问和产品介绍草稿的落款；“公司介绍”放在落款前。改这里不会改已生成的草稿。</p>
    <div id="sigf">${form([["sig_name", "落款姓名"], ["sig_company", "公司名称"], ["sig_contact", "联系方式（邮箱、电话、网站，可多行）", "textarea"], ["sig_intro", "固定公司介绍（可选，英文）", "textarea"]], SIG)}</div>
    <div class="row"><button class="s" id="sigsave">保存</button></div></div></div>
  <div class="card"><h2>独立站导入口（预留）</h2><p class="note">网站做好后，询盘表单按下面的字段名发到本工具（本机地址 /api/intake，POST JSON），进来先是“待核”，人工核对后入库。message 必填。</p>
    <table>${Object.entries(META.intake_fields).map(([k, v]) => `<tr><td><code>${esc(k)}</code></td><td>${esc(v)}</td></tr>`).join("")}</table></div>`}`;
  if (!META.current_employee) {
    $("#llmSource").onchange=syncImportModelSource;syncImportModelSource();
    $("#lsave").onclick = () => run(async () => { const source=$("#llmSource").value;const values={source,model:$("#lm").value,enabled:$("#len").checked};if(source==='network'||$("#networkBase").value.trim())values.network={base_url:$("#networkBase").value.trim(),model:$("#networkModel").value.trim(),key_env:$("#networkKeyEnv").value.trim(),allowed:$("#networkAllowed").checked};await api("/api/llm","POST",values); toast("已保存"); });
    $("#sigsave").onclick = () => run(async () => { SIG = await api("/api/settings", "POST", readForm($("#sigf"))); toast("已保存"); });
    $("#ifetch").onclick = () => run(async () => {
      const url = $("#iu").value.trim(); if (!url) return toast("请先填网址");
      $("#iwait").textContent = "抓取中…";
      try { const r = await api("/api/fetch-url", "POST", { url }); $("#it").value = (r.title ? r.title + "\n" : "") + r.text; guessKind(url); toast("已抓到，请点“保存并解析”"); }
      finally { $("#iwait").textContent = ""; }
    });
  }
  if (!META.current_employee && window._clip) { fillClip(window._clip); window._clip = null; }
  $("#ifs").onchange = (e) => { IQ.status = e.target.value; render(); };
  $("#if").onchange = (e) => { const f = e.target.files[0]; if (!f) return; const r = new FileReader(); r.onload = () => { $("#it").value = r.result; }; r.readAsText(f); };
  $("#igo").onclick = () => run(async () => {
    $("#iwait").textContent = "保存中…";
    const r = await api("/api/imports", "POST", { kind: $("#ik").value, source: $("#is").value, source_type: $("#ist").value, page_url: $("#iu").value, raw_text: $("#it").value, by: me() });
    $("#iwait").textContent = META.current_employee ? "正在按本地规则整理…" : "本机模型解析中，第一次可能要半分钟…";
    try { await api("/api/imports/" + r.id + "/parse", "POST", {}); } finally { $("#iwait").textContent = ""; }
    IQ.status = "待核"; await viewImports(app); reviewImport(r.id);
  });
}
const IMP_FIELDS = {
  客户: () => [["company", "公司名称*"], ["website", "官网"], ["country", "国家/地区"], ["business_type", "商业类型"], ["stage", "客户阶段", "select", META.stages],
    ["categories", "采购品类（顿号分隔）"], ["owner", "负责人", "select", META.owners], ["source_type", "客户来源类型", "select", ["", ...META.source_types]],
    ["notes", "备注", "textarea"], ["buyer_message", "买家原话（有就建采购事项）", "textarea"]],
  产品: () => [["name", "产品名称*"], ["code", "款号"], ["category", "人群", "select", ["", ...META.categories]], ["material", "成分"], ["moq", "普通起订量"], ["moq_custom", "定制起订量"],
    ["sizes", "尺码"], ["sample_terms", "样品条件"], ["lead_time", "生产/运输时间"], ["customization", "可定制项"], ["url", "产品链接"], ["description", "产品描述（已去平台内容，请再看一遍）", "textarea"], ["notes", "备注", "textarea"]],
  询盘: () => [["company", "公司名称*（选了已有公司可不填）"], ["country", "国家/地区"], ["contact_name", "联系人"], ["email", "邮箱"], ["website", "官网"], ["product", "产品"],
    ["quantity", "数量"], ["material", "成分要求"], ["deadline", "交期"], ["destination", "目的地"], ["owner", "负责人", "select", META.owners],
    ["source_type", "客户来源类型", "select", ["", ...META.source_types]], ["summary_zh", "中文概括（仅参考）", "textarea"], ["buyer_message", "买家原话（存为客户原文）", "textarea"]],
};
const versionFields = { composition: "成分", construction: "针织组织", decoration: "装饰工艺", gauge: "针距",
  sizes: "尺码", moq: "普通起订量", moq_custom: "定制起订量" };
const versionChannels = { archive: "历史来源", site: "留档页面", simulation: "离线模拟" };
function versionFact(fact) {
  if (!fact) return "来源未摘录";
  return `${esc(fact.value || "原字段为空")}<br><small>${esc(fact.label)} · ${esc(fact.locator)}</small>`;
}
function versionPanel(d) {
  const v = d.candidate_version;
  if (!v) return "";
  const options = d.related_versions.filter((x) => x.id !== v.id)
    .map((x) => [String(x.id), `${versionChannels[x.channel]} · ${x.revision} · 候选 #${x.import_id}`]);
  const facts = Object.entries(v.fields).map(([field, fact]) => {
    const review = (d.field_reviews || []).find((item) => item.field === field);
    const status = review ? `${esc(review.status)} · ${esc(review.review_ref)}<br><small>${esc(review.reviewer)} · ${esc(review.reviewed_at)} · ${esc(review.evidence)}</small>` : "待核";
    return `<tr><td>${esc(versionFields[field] || field)}</td><td>${versionFact(fact)}</td><td>${status}</td></tr>`;
  }).join("");
  return `<details><summary>来源版本与字段审核 · ${esc(v.style)} · ${esc(v.revision)}</summary>
    <p>${esc(versionChannels[v.channel])} · ${esc(v.source_ref)}</p>
    <table><thead><tr><th>字段</th><th>本版原值及依据</th><th>本版审核</th></tr></thead><tbody>${facts}</tbody></table>
    ${options.length ? `<label for="iversion">与同款其他版本对照</label><select id="iversion">${opts([["", "请选择对照版本"], ...options], "")}</select><div id="iversiondiff" aria-live="polite"></div>` : ""}</details>`;
}
function versionDiff(data) {
  const statuses = { same: "相同", both_empty: "双方字段均空", changed: "来源原值不同", left_empty: "对照版字段为空",
    right_empty: "本版字段为空", left_unobserved: "对照来源未摘录", right_unobserved: "本版来源未摘录", both_unobserved: "双方均未摘录" };
  const rows = Object.entries(data.fields).map(([key, f]) => `<tr><td>${esc(versionFields[key] || key)}</td><td>${versionFact(f.left)}</td><td>${versionFact(f.right)}</td><td>${esc(statuses[f.status])}</td></tr>`).join("");
  return `<p>${data.relation === "same_source_versions" ? "同来源版本对照" : "不同来源对照"} · 可比字段原值差异 ${esc(data.change_count)} 项 · 至少一方未摘录 ${esc(data.unobserved_count)} 项</p>
    <table><thead><tr><th>字段</th><th>对照版</th><th>本版</th><th>结果</th></tr></thead><tbody>${rows}</tbody></table>`;
}
const candidateFieldLabels = { name: "产品款型", category: "适用人群", material: "成分", sizes: "尺码标签",
  moq: "普通起订量", moq_custom: "定制起订量", sample_terms: "样品条件", lead_time: "大货交期",
  construction: "针织组织", gauge: "针距", measurements: "成衣测量", size_chart: "成衣尺码表", net_weight: "成衣净重" };
function candidateEvidence(result) {
  const fields = result.field_evidence;
  if (!fields) return "";
  const rows = Object.entries(candidateFieldLabels).filter(([key]) => fields[key]).map(([key, label]) => {
    const fact = fields[key];
    return `<tr><td>${label}</td><td>${esc(result[key] || "留空")}</td><td>${esc(fact.locator || "")}</td><td>${esc(fact.reason || "来源候选，供货条件待核")}</td></tr>`;
  }).join("");
  const side = (item) => item ? `${esc(item.label || "")} · ${esc(item.value || "留空")}<br><small>${esc(item.locator || "")}</small>` : "来源未摘录";
  const relations = { same_field: "同一字段", different_scope: "适用条件不同", source_only: "单侧来源" };
  const states = { same: "值一致", changed: "值不同", left_empty: "一侧为空", right_empty: "对照栏为空",
    both_empty: "双方为空", left_unobserved: "一侧未摘录", right_unobserved: "对照方未摘录", both_unobserved: "双方均未摘录" };
  const diffs = (result.differences || []).map((r) => {
    const label = r.relation === "same_field" ? states[r.status] : relations[r.relation];
    return `<tr><td>${side(r.left)}</td><td>${side(r.right)}</td><td>${esc(label)}<br>${esc(r.reason)}</td></tr>`;
  }).join("");
  return `<details><summary>产品资料、出处与待核项</summary><table><thead><tr><th>字段</th><th>候选值</th><th>来源位置</th><th>待核说明</th></tr></thead><tbody>${rows}</tbody></table></details>
    ${diffs ? `<details><summary>来源差异与适用条件（${result.differences.length} 项）</summary><table><thead><tr><th>一侧依据</th><th>对照依据</th><th>核对说明</th></tr></thead><tbody>${diffs}</tbody></table></details>` : ""}`;
}
async function reviewImport(id) {
  const d = await api("/api/imports/" + id);
  const comps = d.kind === "产品" ? [] : await api("/api/companies");
  const r = { owner: me(), ...d.result };
  if (Array.isArray(r.categories)) r.categories = r.categories.join("、");
  const h = d.hints;
  const contacts = r.contacts || [];
  $("#irev").innerHTML = `<div class="card"><h2>核对导入 #${d.id}（${esc(d.kind)} · ${esc(d.source)}）</h2>
    <div class="warnbox">${esc(d.parse_note || "还没解析")}。下面每一项都请对照右边原文核对，原文没写的留空，不要猜。</div>
    ${h.duplicates.length ? dupHtml(h.duplicates) : ""}${h.blacklist.length ? `<div class="badbox">黑名单提示：${h.blacklist.map(esc).join("；")}</div>` : ""}
    ${h.product_same_code ? `<div class="warnbox">款号已存在：${esc(h.product_same_code.name)}（#${h.product_same_code.id}）。确认后不会覆盖现有资料，不一致的地方记入“来源冲突”。</div>` : ""}
    ${r.is_spam ? `<div class="badbox">模型认为可能是垃圾询盘：${esc(r.spam_reason || "")}</div>` : ""}
    ${r.missing && r.missing.length ? `<div class="note">还缺：${r.missing.map(esc).join("、")}</div>` : ""}
    ${versionPanel(d)}
    ${d.kind === "产品" ? candidateEvidence(r) : ""}
    <div class="two"><div id="iform">
      ${d.kind !== "产品" ? `<label>关联已有公司（不选就新建）</label><select name="company_id">${opts([["", "（新建公司）"], ...comps.map((c) => [String(c.id), c.name])], "")}</select>` : ""}
      ${form(IMP_FIELDS[d.kind](), r)}
      ${d.kind === "询盘" ? `<label style="color:inherit"><input type="checkbox" name="is_spam" ${r.is_spam ? "checked" : ""} style="width:auto"> 标为垃圾询盘（汇总可区分，不删除）</label>` : ""}
      ${d.kind === "客户" ? `<h3>联系人</h3><div id="icts">${contacts.map((p, i) => `<div class="grid ict"><div><label>姓名</label><input data-k="name" value="${esc(p.name)}"></div><div><label>职位</label><input data-k="title" value="${esc(p.title)}"></div><div><label>邮箱</label><input data-k="email" value="${esc(p.email)}"></div><div><label>电话</label><input data-k="phone" value="${esc(p.phone)}"></div></div>`).join("") || '<div class="note">原文里没有找到联系人</div>'}</div>` : ""}
      <div class="row"><button class="b" id="iok">确认入库</button><button class="s" id="ire">重新解析</button><button class="s" id="idis">放弃</button><button class="s" onclick="$('#irev').innerHTML=''">先不处理</button></div><div id="idup"></div>
    </div><div><label>原文（已去掉网页代码）</label><div class="msg" style="max-height:520px;overflow:auto">${esc(d.raw_text)}</div></div></div></div>`;
  const pick = $("#iversion");
  if (pick) pick.onchange = () => run(async () => {
    const selected = pick.value;
    const target = $("#iversiondiff");
    target.textContent = selected ? "正在对照…" : "";
    if (!selected) return;
    try {
      const comparison = await api("/api/imports/" + id + "/compare?baseline=" + encodeURIComponent(selected));
      if (selected === pick.value) target.innerHTML = versionDiff(comparison);
    } catch (error) {
      if (selected === pick.value) target.textContent = error.message;
    }
  });
  if (d.candidate_version?.channel === "simulation") {
    $("#iok").disabled = true;
    $("#iok").title = "模拟版本仅供核对";
  }
  if (d.d09_receipt_status) {
    $("#ire").disabled = true;
    $("#ire").title = "请在八款留档采集页面按同一批次重试";
    if (d.d09_receipt_status !== "success") {
      $("#iok").disabled = true;
      $("#iok").title = "采集结果仍需进一步核对";
    }
  }
  const collect = () => {
    const o = readForm($("#iform"));
    if (d.kind === "客户") o.contacts = [...document.querySelectorAll(".ict")].map((g) => Object.fromEntries([...g.querySelectorAll("input")].map((i) => [i.dataset.k, i.value])));
    return o;
  };
  const ok = (force) => run(async () => {
    try {
      const res = await api("/api/imports/" + id + "/confirm", "POST", { data: collect(), by: me(), force });
      toast(res.conflicts && res.conflicts.length ? "已记入来源冲突，现有资料未覆盖" : "已入库");
      if (res.inquiry_id) nav("inquiries", res.inquiry_id); else if (res.company_id) nav("companies", res.company_id); else nav("products");
    } catch (e) { if (!e.dups) throw e; $("#idup").innerHTML = dupHtml(e.dups) + '<button class="s" id="iforce">已核对，确实是另一家公司，仍然新建</button>'; $("#iforce").onclick = () => ok(true); }
  });
  $("#iok").onclick = () => ok(false);
  $("#ire").onclick = () => run(async () => { toast("解析中…"); await api("/api/imports/" + id + "/parse", "POST", {}); reviewImport(id); });
  $("#idis").onclick = () => run(async () => { const reason = prompt("放弃原因：", "不是客户/重复"); if (reason === null) return; await api("/api/imports/" + id + "/discard", "POST", { by: me(), reason }); render(); });
}

// ------------------------------------------------------------ 启动
(async () => {
  META = await api("/api/meta");
  let saved = null; try { saved = localStorage.getItem("me"); } catch (e) {}
  $("#me").innerHTML = META.current_employee
    ? opts([META.current_employee], META.current_employee) : opts(META.owners, saved || META.owners[0]);
  $("#me").disabled = Boolean(META.current_employee);
  $("#me").onchange = () => { try { localStorage.setItem("me", me()); } catch (e) {} render(); };
  render();
})();
