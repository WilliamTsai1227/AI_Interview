// 管理後台（#admin）：會員點數與點數設定（購買制；1 點約等於 NT$1 的 AI 成本）。
// 進入條件（後端每個 API 都會檢查）：帳號在 ADMIN_GOOGLE_EMAILS 名單、這次用 Google 登入、輸入後台帳號密碼。
// 後台工作階段只存在 sessionStorage（關掉分頁就失效），到期後要重新輸入密碼。
import { api } from "../api.js";
import { dots, h, icon, replace } from "../dom.js";
import { fmtDate, fmtDay, S } from "../store.js";
import { closeModal, errorToast, openModal, seg, setHead, toast } from "../ui.js";

const KEY = "ai-admin-session";
const fmtN = (n) => (n == null ? "不限" : Number(n).toLocaleString());
const fmtP = (n) => (n == null ? "不限" : (Math.round(Number(n) * 10) / 10).toLocaleString());

function loadSession() {
  try {
    const s = JSON.parse(sessionStorage.getItem(KEY) || "null");
    return s && new Date(s.expires_at) > new Date() ? s : null;
  } catch { return null; }
}
function saveSession(s) { try { s ? sessionStorage.setItem(KEY, JSON.stringify(s)) : sessionStorage.removeItem(KEY); } catch { /* ignore */ } }

let redraw = () => {};

/** 後台 API：帶後台工作階段；工作階段失效 → 回到輸入密碼畫面。 */
async function adm(path, opts = {}) {
  const s = loadSession();
  try {
    return await api(`/admin${path}`, { ...opts, headers: { ...(opts.headers || {}), "X-Admin-Session": s?.session || "" } });
  } catch (e) {
    if (e.code === "ADMIN_SESSION_REQUIRED") { saveSession(null); closeModal(); toast("後台工作階段已過期，請重新輸入密碼"); redraw(); }
    throw e;
  }
}

export async function render(view, _arg, ctx) {
  setHead("lock", "管理後台");
  const wrap = h("div", { class: "wrap wide doc" }, h("div", { class: "center-load" }, dots()));
  view.append(wrap);
  if (!S.me?.admin_console) {
    replace(wrap, h("h1", null, "管理後台"),
      h("p", { class: "muted", style: "margin-top:8px" }, "這個帳號無法使用管理後台。管理員請用指定的 Google 帳號登入。"));
    return;
  }
  const state = { tab: "members", q: "", plan: "", over: false };
  redraw = () => { if (ctx.isCurrent()) draw(); };
  const draw = () => (loadSession() ? dashboard(wrap, state, draw) : lockScreen(wrap, draw));
  draw();
  return () => { redraw = () => {}; };
}

// ---------- 輸入後台帳號密碼 ----------
function lockScreen(wrap, done) {
  const user = h("input", { class: "inp", placeholder: "後台帳號", autocomplete: "username", "aria-label": "後台帳號" });
  const pw = h("input", { class: "inp", type: "password", placeholder: "後台密碼", autocomplete: "current-password", "aria-label": "後台密碼" });
  const err = h("div", { class: "form-err" });
  const btn = h("button", { class: "btn pri", type: "submit" }, "進入後台");
  const form = h("form", { class: "adm-lock", onsubmit: async (e) => {
    e.preventDefault();
    err.textContent = "";
    btn.disabled = true;
    try {
      const r = await api("/admin/console/login", { method: "POST", body: { username: user.value, password: pw.value } });
      saveSession(r);
      done();
    } catch (ex) { err.textContent = ex.message; pw.value = ""; pw.focus(); }
    finally { btn.disabled = false; }
  } },
  h("div", { class: "adm-lock-ic" }, icon("lock", 22)),
  h("h1", null, "管理後台"),
  h("p", { class: "muted" }, `已用 Google 登入 ${S.me.user.email}。請再輸入後台帳號密碼。`),
  user, pw, err, btn);
  replace(wrap, form);
  user.focus();
}

// ---------- 主畫面 ----------
async function dashboard(wrap, state, draw) {
  const s = loadSession();
  const body = h("div", { class: "adm-body" }, h("div", { class: "center-load" }, dots()));
  replace(wrap,
    h("div", { class: "adm-top" },
      h("h1", null, "管理後台"),
      h("span", { class: "faint", style: "font-size:.84rem" }, `工作階段到 ${new Date(s.expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`),
      h("button", { class: "btn out sm", type: "button", onclick: () => { saveSession(null); draw(); } }, icon("lock", 14), "鎖定")),
    h("div", { style: "margin:18px 0 16px" }, seg([["members", "會員"], ["plans", "點數設定"]], state.tab, (t) => { state.tab = t; draw(); })),
    body);
  try {
    const plans = (await adm("/plans")).items;
    if (state.tab === "plans") settingsTab(body, plans, (await adm("/credit-packs")).items, await adm("/credit-settings"), draw);
    else await membersTab(body, plans, state);
  } catch (e) {
    if (e.code !== "ADMIN_SESSION_REQUIRED") replace(body, h("p", { class: "form-err" }, e.message));
  }
}

// ---------- 會員 ----------
async function membersTab(body, plans, state) {
  const planName = Object.fromEntries(plans.map((p) => [p.code, p.name]));
  const q = h("input", { class: "inp", value: state.q, placeholder: "搜尋 Email 或名稱", "aria-label": "搜尋會員", style: "max-width:260px" });
  const planSel = h("select", { class: "selx", "aria-label": "等級", onchange: (e) => { state.plan = e.target.value; load(); } },
    h("option", { value: "" }, "全部等級"), plans.map((p) => h("option", { value: p.code, selected: p.code === state.plan }, p.name)));
  const over = h("label", { class: "row", style: "font-size:.88rem;gap:6px" },
    h("input", { type: "checkbox", checked: state.over, onchange: (e) => { state.over = e.target.checked; load(); } }), "只看點數用完的");
  let t;
  q.addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => { state.q = q.value.trim(); load(); }, 300); });
  const list = h("div", { class: "tbl-w" });
  replace(body, h("div", { class: "row", style: "margin-bottom:14px;gap:12px" }, q, planSel, over), list);

  async function load() {
    replace(list, h("div", { class: "center-load" }, dots()));
    const p = new URLSearchParams({ limit: "200" });
    if (state.q) p.set("q", state.q);
    if (state.plan) p.set("plan", state.plan);
    if (state.over) p.set("over_quota", "true");
    let items;
    try { items = (await adm(`/users?${p}`)).items; } catch (e) { replace(list, h("p", { class: "form-err", style: "padding:14px" }, e.message)); return; }
    if (!items.length) { replace(list, h("p", { class: "muted", style: "padding:14px" }, "沒有符合的會員")); return; }
    replace(list, h("table", null,
      h("thead", null, h("tr", null, h("th", null, "會員"), h("th", null, "等級"), h("th", { class: "n" }, "剩餘點數"),
        h("th", { class: "n" }, "本月用掉"), h("th", { class: "n" }, "呼叫"))),
      h("tbody", null, items.map((u) => h("tr", { class: "adm-row", tabindex: "0", onclick: () => memberModal(u.id, plans, load),
        onkeydown: (e) => { if (e.key === "Enter") memberModal(u.id, plans, load); } },
      h("td", null, h("b", null, u.display_name),
        h("div", { class: "faint", style: "font-size:.82rem" }, u.email)),
      h("td", null, planName[u.plan] || u.plan, u.plan_expires_at ? h("div", { class: "faint", style: "font-size:.82rem" }, `${fmtDay(u.plan_expires_at)} 到期`) : null),
      h("td", { class: "n" }, u.unlimited ? "不限" : h("span", { class: u.balance <= 0 ? "adm-neg" : "" }, fmtP(u.balance))),
      h("td", { class: "n" }, fmtP(u.credits_used)),
      h("td", { class: "n" }, u.calls))))));
  }
  await load();
}

async function memberModal(uid, plans, reload) {
  openModal({ title: "會員點數", body: [h("div", { class: "center-load" }, dots())] });
  let d;
  try { d = await adm(`/users/${uid}/usage`); } catch (e) { closeModal(); if (e.code !== "ADMIN_SESSION_REQUIRED") errorToast(e); return; }
  const m = d.membership;
  const planSel = h("select", { class: "selx", "aria-label": "等級" },
    plans.filter((p) => p.is_active || p.code === m.raw_plan).map((p) => h("option", { value: p.code, selected: p.code === m.raw_plan }, p.name)));
  const exp = h("input", { class: "inp", type: "date", "aria-label": "等級到期日", value: m.plan_expires_at ? m.plan_expires_at.slice(0, 10) : "" });
  const add = h("input", { class: "inp", type: "number", step: "1", placeholder: "例如 100；負數＝收回", "aria-label": "補發點數" });
  const reason = h("input", { class: "inp", maxlength: 300, placeholder: "原因（選填，會記在紀錄裡）", "aria-label": "原因" });
  const err = h("div", { class: "form-err" });
  const save = h("button", { class: "btn pri", type: "button", onclick: async () => {
    err.textContent = "";
    const body = { plan: planSel.value, reason: reason.value.trim() || null,
      plan_expires_at: exp.value ? new Date(`${exp.value}T23:59:59`).toISOString() : null };
    if (add.value !== "" && Number(add.value) !== 0) body.add_credits = Number(add.value);
    save.disabled = true;
    try { await adm(`/users/${uid}/membership`, { method: "PATCH", body }); toast("已更新"); closeModal(); reload(); }
    catch (e) { err.textContent = e.message; }
    finally { save.disabled = false; }
  } }, "儲存");
  const nx = m.next_expiry;
  openModal({ title: "會員點數", body: [
    h("div", { class: "adm-stats" },
      stat("等級", m.plan_name + (m.plan !== m.raw_plan ? "（已到期）" : "")),
      stat("剩餘點數", m.unlimited ? "不限" : fmtP(m.credits_remaining)),
      stat("欠款", fmtP(m.debt)),
      stat("最近到期", nx ? `${fmtP(nx.credits)} 點・${fmtDay(nx.at)}` : "—"),
      stat("本月用掉", `${fmtP(m.credits_used)} 點`)),
    h("div", { class: "adm-form" },
      field("等級", planSel), field("等級到期日（留白＝不到期）", exp), field("補發點數（一年後過期）", add), field("原因", reason)),
    h("p", { class: "faint", style: "font-size:.82rem;margin-top:8px" }, "補發的點數從今天起一年後過期；收回時先收最早到期的。付費會員：Live 不限長度；不限（內部）：不扣點。"),
    err,
    h("div", { class: "row", style: "justify-content:flex-end;margin-top:12px" },
      h("button", { class: "btn out", type: "button", onclick: closeModal }, "取消"), save),
    d.grants?.length ? [h("h3", { class: "adm-h" }, "點數紀錄"), miniTable(["入帳", "來源", "點數", "剩下", "到期", "備註"],
      d.grants.map((g) => [fmtDate(g.created_at), g.source_label, fmtP(g.credits), fmtP(g.remaining),
        `${fmtDay(g.expires_at)}${g.expired ? "（已過期）" : ""}`, g.note || ""]))] : null,
    d.this_month_by_purpose.length ? [h("h3", { class: "adm-h" }, "本月各功能用量"), miniTable(["功能", "呼叫", "點數", "輸入", "輸出"],
      d.this_month_by_purpose.map((r) => [r.purpose, r.calls, fmtP(r.credits), fmtN(r.input_tokens), fmtN(r.output_tokens)]))] : null,
    d.payments?.length ? [h("h3", { class: "adm-h" }, "付款紀錄"), miniTable(["時間", "訂單", "商品", "金額", "狀態"],
      d.payments.map((p) => [fmtDate(p.created_at), p.order_no, p.product, `NT$${p.amount_twd}`,
        { paid: "已付款", failed: "失敗", pending: "未完成" }[p.status] + (p.failure_message ? `（${p.failure_message}）` : "")]))] : null,
    d.history.length ? [h("h3", { class: "adm-h" }, "每月用量"), miniTable(["月份", "呼叫", "點數", "token"],
      d.history.map((r) => [r.period_start.slice(0, 7), r.call_count, fmtP(r.credits_used), fmtN(r.total_tokens)]))] : null,
    d.plan_changes.length ? [h("h3", { class: "adm-h" }, "異動紀錄"), miniTable(["時間", "等級", "點數", "原因"],
      d.plan_changes.map((c) => [fmtDate(c.created_at), c.from_plan === c.to_plan ? c.to_plan : `${c.from_plan || "—"} → ${c.to_plan}`,
        c.credits_added ? (c.credits_added > 0 ? `+${fmtP(c.credits_added)}` : fmtP(c.credits_added)) : "", c.reason || ""]))] : null,
  ] });
}

// ---------- 點數設定：註冊贈點、會員等級、點數包價格 ----------
function settingsTab(body, plans, packs, cfg, draw) {
  const signup = h("input", { class: "inp", type: "number", min: "0", step: "1", value: String(cfg.signup_credits), "aria-label": "註冊贈點",
    style: "max-width:120px" });
  const sErr = h("span", { class: "form-err" });
  const sSave = h("button", { class: "btn out sm", type: "button", onclick: async () => {
    sErr.textContent = "";
    const v = Number(signup.value);
    if (!(v >= 0)) { sErr.textContent = "請填 0 以上的數字"; return; }
    sSave.disabled = true;
    try { await adm("/credit-settings", { method: "PUT", body: { signup_credits: v } }); toast("已儲存"); draw(); }
    catch (e) { sErr.textContent = e.message; }
    finally { sSave.disabled = false; }
  } }, "儲存");
  replace(body,
    h("h3", { class: "adm-h", style: "margin-top:0" }, "註冊贈點"),
    h("div", { class: "row", style: "gap:10px" }, signup, h("span", null, "點"), sSave, sErr),
    h("p", { class: "faint", style: "font-size:.82rem;margin-top:6px" },
      `新帳號註冊時送的點數（0＝不送），只影響之後註冊的人。每一筆點數都是 ${Math.round(cfg.valid_days / 365)} 年後過期。`),
    h("h3", { class: "adm-h" }, "點數包"),
    h("div", { class: "tbl-w" }, h("table", null,
      h("thead", null, h("tr", null, h("th", null, "點數包"), h("th", null, "價格"), h("th", null, "每點"), h("th", null, ""))),
      h("tbody", null, packs.map((k) => h("tr", null,
        h("td", null, h("b", null, `${fmtP(k.credits)} 點`), h("div", { class: "faint", style: "font-size:.82rem" }, k.code)),
        h("td", null, `NT$${k.price_twd.toLocaleString()}`), h("td", null, `NT$${(k.price_twd / k.credits).toFixed(2)}`),
        h("td", null, h("button", { class: "btn out sm", type: "button", onclick: () => packModal(k, draw) }, icon("pencil", 14), "編輯"))))))),
    h("h3", { class: "adm-h" }, "會員等級"),
    h("div", { class: "tbl-w" }, h("table", null,
      h("thead", null, h("tr", null, h("th", null, "等級"), h("th", null, "扣點"), h("th", null, "Live 上限"), h("th", { class: "n" }, "會員"), h("th", null, ""))),
      h("tbody", null, plans.filter((p) => p.is_active).map((p) => h("tr", null,
        h("td", null, h("b", null, p.name), h("div", { class: "faint", style: "font-size:.82rem" }, p.code)),
        h("td", null, p.unlimited ? "不扣點" : "扣點"),
        h("td", null, p.live_max_minutes == null ? "不限" : p.live_max_minutes === 0 ? "不能用" : `${p.live_max_minutes} 分鐘`),
        h("td", { class: "n" }, p.members),
        h("td", null, h("button", { class: "btn out sm", type: "button", onclick: () => planModal(p, draw) }, icon("pencil", 14), "編輯"))))))),
    h("p", { class: "faint", style: "font-size:.82rem;margin-top:6px" },
      "免費會員：還沒買過點數的人。付費會員：買過點數的人（付款成功會自動升級）。不限：內部或測試帳號，不扣點。"));
}

function packModal(k, draw) {
  const price = h("input", { class: "inp", type: "number", min: "1", step: "1", value: String(k.price_twd), "aria-label": "價格" });
  const err = h("div", { class: "form-err" });
  const save = h("button", { class: "btn pri", type: "button", onclick: async () => {
    err.textContent = "";
    const v = Number(price.value);
    if (!Number.isInteger(v) || v < 1) { err.textContent = "價格要是大於 0 的整數"; return; }
    save.disabled = true;
    try {
      await adm(`/credit-packs/${encodeURIComponent(k.code)}`, { method: "PUT", body: { price_twd: v } });
      toast("已儲存"); closeModal(); draw();
    } catch (e) { err.textContent = e.message; }
    finally { save.disabled = false; }
  } }, "儲存");
  openModal({ title: `編輯點數包：${fmtP(k.credits)} 點`, body: [
    h("div", { class: "adm-form" }, field("價格（NT$）", price)),
    h("p", { class: "faint", style: "font-size:.82rem;margin-top:10px" }, "改價格會立即套用到購買頁與之後建立的訂單。"),
    err,
    h("div", { class: "row", style: "justify-content:flex-end;margin-top:12px" },
      h("button", { class: "btn out", type: "button", onclick: closeModal }, "取消"), save),
  ] });
}

function planModal(p, draw) {
  const name = h("input", { class: "inp", value: p.name, maxlength: 40, "aria-label": "顯示名稱" });
  const live = h("input", { class: "inp", type: "number", min: "0", value: p.live_max_minutes == null ? "" : String(p.live_max_minutes),
    placeholder: "留白＝不限；0＝不能用", "aria-label": "Live 最長分鐘" });
  const err = h("div", { class: "form-err" });
  const save = h("button", { class: "btn pri", type: "button", onclick: async () => {
    err.textContent = "";
    if (!name.value.trim()) { err.textContent = "請填名稱"; return; }
    save.disabled = true;
    try {
      await adm(`/plans/${encodeURIComponent(p.code)}`, { method: "PUT", body: {
        name: name.value.trim(), live_max_minutes: live.value === "" ? null : Number(live.value) } });
      toast("已儲存"); closeModal(); draw();
    } catch (e) { err.textContent = e.message; }
    finally { save.disabled = false; }
  } }, "儲存");
  openModal({ title: `編輯等級：${p.name}`, body: [
    h("div", { class: "adm-form" }, field("顯示名稱", name), field("Live 對談最長分鐘", live)),
    h("p", { class: "faint", style: "font-size:.82rem;margin-top:10px" }, "改了會立即套用到這個等級的所有會員。"),
    err,
    h("div", { class: "row", style: "justify-content:flex-end;margin-top:12px" },
      h("button", { class: "btn out", type: "button", onclick: closeModal }, "取消"), save),
  ] });
}

// ---------- 小元件 ----------
const field = (label, el) => h("label", { class: "adm-f" }, h("span", null, label), el);
const stat = (label, v) => h("div", { class: "adm-stat" }, h("span", null, label), h("b", null, v));
const miniTable = (cols, rows) => h("div", { class: "tbl-w" }, h("table", null,
  h("thead", null, h("tr", null, cols.map((c) => h("th", null, c)))),
  h("tbody", null, rows.map((r) => h("tr", null, r.map((c) => h("td", null, c)))))));
