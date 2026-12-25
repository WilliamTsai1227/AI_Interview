// 設定：一般／個人資料／履歷／連接 Notion（MCP 連接器）／帳號。
import { del, get, patch, post, put, uploadFile } from "../api.js";
import { h, icon, replace } from "../dom.js";
import { renderSide, setTheme } from "../shell.js";
import { requireLogin } from "../guest.js";
import { fmtDay, fmtSize, LANGS, loadMe, loadResumes, MODES, PERSONAS, prefs, resumesFull, S } from "../store.js";
import { closeModal, confirmBox, copyText, errorToast, openModal, toast } from "../ui.js";
import { chooseNotionPage } from "./notion.js";
import { balanceText, openWallet } from "./wallet.js";
import { field, ghInput, listRepos, profileFields } from "./profile.js";
import { openResumePreview } from "./resumePreview.js";


// 「個人資料」和能力落差分析的補充資料是同一份（/career/profile），兩邊都能改
const TABS = [["general", "一般", "gear"], ["profile", "個人資料", "brief"], ["resume", "履歷", "file"], ["mcp", "連接 Notion", "link"], ["invite", "邀請朋友", "gift"], ["account", "帳號", "user"]];
let current = "general";
let changed = null;

function select(options, value, onChange, label) {
  return h("select", { class: "selx", "aria-label": label, onchange: (e) => onChange(e.target.value) },
    options.map(([v, label]) => h("option", { value: v, selected: v === value }, label)));
}

async function savePrefs(p) {
  try {
    S.me = await patch("/me", { preferences: p });
    changed?.();
  } catch (e) { errorToast(e); }
}

function general() {
  const p = prefs();
  return [
    h("div", { class: "srow" }, h("span", null, "主題"),
      select([["light", "淺色"], ["dark", "深色"], ["system", "跟隨系統"]], S.theme || "light", (v) => setTheme(v), "主題")),
    h("div", { class: "srow" }, h("span", null, "預設面試長度"),
      select(Object.entries(MODES).map(([k, m]) => [k, `${m.name} ${m.n} 題`]), p.default_length, (v) => savePrefs({ default_length: v }), "預設面試長度")),
    h("div", { class: "srow" }, h("span", null, "預設面試語言"),
      select(Object.entries(LANGS), p.default_language, (v) => savePrefs({ default_language: v }), "預設面試語言")),
    h("div", { class: "srow" }, h("span", null, "預設面試官風格"),
      select(Object.entries(PERSONAS).map(([k, x]) => [k, x.name]), p.default_persona, (v) => savePrefs({ default_persona: v }), "預設面試官風格")),
    h("div", { class: "srow" }, h("span", null, "Ava 說話速度"),
      select([["1", "一般（最自然）"], ["1.15", "稍快"], ["1.3", "快"]], String(p.voice_speed ?? 1), (v) => savePrefs({ voice_speed: Number(v) }), "Ava 說話速度")),
    h("div", { class: "srow" }, h("span", null, "回答錄音保留"), h("span", { class: "sv" }, "180 天（逐字稿與評分會保留）")),
  ];
}

// 個人資料：自我介紹、經歷補充、GitHub 帳號、求職意向。填一次，能力落差分析和履歷健檢都會帶入
async function personal(body) {
  const { updated_at: _u, ...p } = await get("/career/profile");
  const pf = profileFields(p);
  const gh = ghInput(p.github_username);
  const ghNote = h("p", { class: "faint", style: "margin:6px 0 0" });
  const err = h("div", { class: "form-err", role: "alert", style: "margin-top:8px" });
  async function check() {
    const owner = gh.value.trim();
    if (!owner) { ghNote.textContent = ""; return; }
    ghNote.textContent = "正在找這個帳號⋯";
    try { const r = await listRepos(owner); ghNote.textContent = `找到 ${r.owner}，有 ${r.repos.length} 個公開 repo。`; }
    catch (e) { ghNote.textContent = e.message; }
  }
  let saving = false;
  const saveBtn = h("button", { class: "btn pri", type: "button", onclick: save }, "儲存");
  async function save() {
    if (saving) return;
    saving = true; saveBtn.disabled = true; err.textContent = "";
    try {
      const r = await put("/career/profile", { ...p, ...pf.read(), github_username: gh.value });
      gh.value = r.github_username;
      toast("已儲存個人資料");
      changed?.();
    } catch (e) { err.textContent = e.message; }
    saving = false; saveBtn.disabled = false;
  }
  replace(body,
    h("p", { class: "faint", style: "margin:12px 0 0" }, "填一次就好：能力落差分析、履歷健檢都會帶入這些資料，在那些頁面改也會同步回來。"),
    pf.about,
    field("GitHub 帳號", "記住後，能力落差分析和履歷健檢會直接列出你的公開 repo", h("div", { class: "row", style: "flex-wrap:nowrap" }, gh,
      h("button", { class: "btn out", type: "button", onclick: check }, "檢查"))),
    ghNote,
    pf.wish,
    err,
    h("div", { class: "row", style: "justify-content:flex-end;margin-top:18px" }, saveBtn));
}

const PARSE = { pending: "等待解析", parsing: "Ava 正在解析", parsed: "AI 已解析", failed: "解析失敗" };

async function resume(body, rerender) {
  const list = await loadResumes();
  const primary = list.find((r) => r.is_primary);
  let detail = null;
  if (primary && primary.parse_status === "parsed") {
    try { detail = await get(`/resumes/${primary.id}`); } catch { /* ignore */ }
  }
  const file = h("input", { type: "file", id: "cvFile", accept: ".pdf,.docx", hidden: true });
  const drop = h("label", { class: "drop", for: "cvFile" }, icon("upload"),
    h("span", { style: "font-weight:500" }, "拖曳檔案到這裡，或點擊上傳"), h("span", { class: "faint" }, "PDF、Word（.docx），10 MB 以內"), file);
  const take = async (f) => {
    if (!f) return;
    if (f.size > 10 * 1024 * 1024) { toast("檔案超過 10 MB"); return; }
    replace(drop, h("span", { style: "font-weight:500" }, `正在上傳 ${f.name}⋯`));
    try {
      const uploadId = await uploadFile("resume", f, { filename: f.name });
      const r = await post("/resumes", { upload_id: uploadId });
      toast(r.parse_status === "parsed" ? "這份履歷之前上傳過了" : "履歷已上傳，Ava 正在解析");
      await loadMe();
      renderSide();
      changed?.();
      rerender();
      pollParse(r.id, rerender);
    } catch (e) { errorToast(e); rerender(); }
  };
  file.onchange = () => take(file.files[0]);
  for (const ev of ["dragenter", "dragover"]) drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); });
  for (const ev of ["dragleave", "drop"]) drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); });
  drop.addEventListener("drop", (e) => take(e.dataTransfer.files[0]));

  const preview = (r) => openResumePreview(r, { onClose: () => setTimeout(() => openSettings("resume")) });
  const rows = list.map((r) => h("div", { class: "file" }, h("span", { class: "fi" }, icon("file")),
    h("button", { type: "button", class: "file-open", title: "預覽履歷", onclick: () => preview(r) },
      h("span", { style: "font-weight:500;display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, r.filename),
      h("span", { class: "faint" }, `${fmtSize(r.size_bytes)}・${fmtDay(r.created_at)}${r.is_primary ? "・主要履歷" : ""}・${PARSE[r.parse_status]}`)),
    h("button", { class: "ib sm", type: "button", "aria-label": "預覽履歷", title: "預覽", onclick: () => preview(r) }, icon("eye")),
    r.is_primary ? null : h("button", { class: "btn ghost sm", type: "button", onclick: async () => {
      try { await patch(`/resumes/${r.id}`, { is_primary: true }); await loadMe(); toast("已設為主要履歷"); changed?.(); rerender(); } catch (e) { errorToast(e); }
    } }, "設為主要"),
    h("button", { class: "ib sm", type: "button", "aria-label": "刪除履歷", onclick: async () => {
      if (!(await confirmBox({ title: "刪除這份履歷？", text: "原始檔會刪除；已完成的面試報告不受影響。", ok: "刪除", danger: true }))) { openSettings("resume"); return; }
      try { await del(`/resumes/${r.id}`); await loadMe(); toast("已刪除"); changed?.(); } catch (e) { errorToast(e); }
      openSettings("resume");
    } }, icon("trash"))));

  const p = detail?.parsed, a = detail?.analysis;
  replace(body,
    h("p", { class: "faint", style: "padding-top:12px" },
      `Ava 依履歷內容出題和評分，不需要另外填寫經歷或技能。最多保留 ${S.resumeMax || 3} 份（目前 ${list.length} 份）。`),
    h("div", { class: "srow col", style: "border:0" }, rows,
      resumesFull() ? h("div", { class: "drop full" }, h("span", { style: "font-weight:500" }, `已經有 ${list.length} 份履歷`),
        h("span", { class: "faint" }, "刪除一份不用的，才能再上傳新的")) : drop),
    primary && primary.parse_status === "failed" ? h("p", { class: "form-err" }, detail?.parse_error || "解析失敗，請換成可以選取文字的 PDF 再上傳") : null,
    p ? h("div", { class: "doc" }, h("div", { class: "sub-h" }, "Ava 從履歷讀到的"),
      h("div", { class: "row", style: "margin-top:8px" }, (p.skills || []).map((s) => h("span", { class: "tagx" }, s))),
      (p.experiences || []).length ? h("ul", { style: "margin-top:10px" }, p.experiences.map((e) =>
        h("li", null, `${e.title}・${e.org}（${e.start || "?"} – ${e.end || "現在"}）`))) : (p.summary ? h("p", { class: "muted", style: "margin-top:10px" }, p.summary) : null),
      a ? h("div", { class: "grid2", style: "margin-top:4px" },
        h("div", null, h("div", { class: "sub-h" }, "履歷亮點"), h("ul", { class: "ticks" }, (a.highlights || []).map((x) => h("li", null, x)))),
        h("div", null, h("div", { class: "sub-h" }, "可以更好"), h("ul", { class: "ticks warn" }, (a.improvements || []).map((x) => h("li", null, x))))) : null,
      h("p", { class: "faint", style: "margin-top:12px" }, "讀錯了嗎？直接修改履歷檔案後重新上傳就好。")) : null);
}

function pollParse(id, rerender, n = 0) {
  if (n > 40) return;
  setTimeout(async () => {
    try {
      const r = await get(`/resumes/${id}`);
      if (r.parse_status === "parsed" || r.parse_status === "failed") {
        if (r.parse_status === "parsed") toast("履歷解析完成");
        await loadMe();
        changed?.();
        if (current === "resume" && document.getElementById("scrim")) rerender();
      } else pollParse(id, rerender, n + 1);
    } catch { /* ignore */ }
  }, 1500);
}

const MCP_DESC = { notion: "把面試報告匯出到你的 Notion，存成「AI Interview」頁面裡的資料庫。" };

async function mcp(body) {
  const res = await get("/mcp-connectors");
  if (!res.enabled) {
    replace(body, h("p", { class: "faint", style: "padding-top:12px" }, "連接功能尚未開放。"));
    return;
  }
  const status = (c) => !c.connected ? "尚未連接"
    : c.status === "error" ? "連線已失效，請重新連接"
    : `已連接${c.account_label ? `（${c.account_label}）` : ""}`;
  const connectBtn = (c, label) => h("button", { class: "btn pri sm", type: "button", onclick: async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try { location.href = (await post(`/mcp-connectors/${c.provider}/start`)).authorize_url; }
    catch (err) { errorToast(err); btn.disabled = false; }
  } }, label);
  const notion = res.items.some((c) => c.provider === "notion" && c.connected) ? await get("/notion").catch(() => null) : null;
  const where = notion?.page ? h("div", { class: "srow" },
    h("div", null, h("div", { style: "font-weight:500" }, "紀錄放在"),
      h("div", { class: "faint" }, notion.page.url ? h("a", { href: notion.page.url, target: "_blank", rel: "noopener", style: "text-decoration:underline" }, notion.page.title) : notion.page.title,
        notion.page.databases.length ? `・${notion.page.databases.map((d) => d.title).join("、")}` : "")),
    h("button", { class: "btn out sm", type: "button", onclick: async () => {
      if (await chooseNotionPage({ title: "更換放紀錄的 Notion 頁面" })) openSettings("mcp");
    } }, "更換頁面")) : null;
  replace(body,
    h("p", { class: "faint", style: "padding-top:12px" }, "授權你自己的帳號。要在 Notion 建立或更新內容前，一定會先讓你確認。"),
    res.items.map((c) => h("div", { class: "srow" },
      h("div", null, h("div", { style: "font-weight:500" }, c.name),
        h("div", { class: "faint" }, MCP_DESC[c.provider] || ""),
        h("div", { class: c.status === "error" ? "form-err" : "faint" }, status(c))),
      !c.connected ? connectBtn(c, "連接")
        : h("div", { class: "row" }, c.status === "error" ? connectBtn(c, "重新連接") : null,
          h("button", { class: "btn out sm danger", type: "button", onclick: async () => {
            if (!(await confirmBox({ title: `中斷 ${c.name} 連線？`, text: "會刪除我們保存的授權，之後要使用需要重新連接。", ok: "中斷連線", danger: true }))) { openSettings("mcp"); return; }
            try { await del(`/mcp-connectors/${c.provider}`); toast(`已中斷 ${c.name} 連線`); } catch (err) { errorToast(err); }
            openSettings("mcp");
          } }, "中斷連線")))), where);
}

function account() {
  const me = S.me;
  const name = h("input", { class: "inp", value: me.user.display_name, "aria-label": "名稱", maxlength: 60 });
  name.addEventListener("change", async () => {
    if (!name.value.trim()) return;
    try { S.me = await patch("/me", { display_name: name.value.trim() }); renderSide(); toast("已儲存"); } catch (e) { errorToast(e); }
  });
  return [
    h("div", { class: "srow col" }, h("span", null, "名稱"), name),
    h("div", { class: "srow" }, h("span", null, "Email"), h("span", { class: "sv" }, me.user.email)),
    h("div", { class: "srow" }, h("span", null, "登入方式"), h("span", { class: "sv" },
      [me.user.has_password ? "Email 與密碼" : null, (me.user.providers || []).includes("google") ? "Google" : null].filter(Boolean).join("、") || "Email 與密碼")),
    // 購買制：購買的點數永久有效、贈點一年後過期（先扣贈點）；免費會員的 Live 有長度上限
    h("div", { class: "srow" }, h("span", null, "會員"),
      h("span", { class: "sv" }, [me.membership?.plan_name || "免費會員",
        me.usage.live_max_minutes === 0 ? "不含 Live 面試" : me.usage.live_max_minutes ? `Live 面試最長 ${me.usage.live_max_minutes} 分鐘` : null,
        me.membership?.plan_expires_at ? `${fmtDay(me.membership.plan_expires_at)} 到期` : null].filter(Boolean).join("・"))),
    h("div", { class: "srow" }, h("span", null, "點數"),
      h("span", { class: "sv" }, balanceText(me.usage, me.membership)),
      me.membership?.unlimited ? null : h("button", { class: "btn out sm", type: "button", onclick: () => openWallet() }, "點數錢包")),
    h("div", { class: "srow" }, h("span", null, "刪除所有面試紀錄與錄音"),
      h("button", { class: "btn out sm danger", type: "button", onclick: async () => {
        if (!(await confirmBox({ title: "刪除所有面試紀錄？", text: "所有面試報告、逐字稿和錄音都會刪除，無法復原。", ok: "全部刪除", danger: true }))) return;
        try { const r = await del("/me/interviews", { confirm: "DELETE" }); toast(`已刪除 ${r.deleted} 場面試`); await loadMe(); changed?.(); } catch (e) { errorToast(e); }
      } }, "全部刪除")),
    h("div", { class: "srow" }, h("span", null, "刪除帳號"),
      h("button", { class: "btn out sm danger", type: "button", onclick: () => deleteAccount() }, "刪除帳號")),
  ];
}

// ---------- 邀請朋友：我的邀請碼與連結、填邀請碼或活動碼 ----------
const fmtN = (n) => (Math.round((n || 0) * 10) / 10).toLocaleString();

async function invite(box) {
  const d = await get("/me/invite");
  const code = h("input", { class: "inp", type: "text", placeholder: "輸入邀請碼或活動碼", "aria-label": "邀請碼或活動碼",
    maxlength: 40, autocomplete: "off", autocapitalize: "characters", spellcheck: false });
  const go = h("button", { class: "btn pri sm", type: "submit" }, "兌換");
  const form = h("form", { class: "inv-redeem", onsubmit: async (e) => {
    e.preventDefault();
    if (!code.value.trim()) { code.focus(); return; }
    go.disabled = true;
    try {
      const r = await post("/me/redeem", { code: code.value });
      toast(r.message);
      await loadMe(); renderSide();
      openSettings("invite");
    } catch (ex) { errorToast(ex); }
    finally { go.disabled = false; }
  } }, code, go);
  const capLeft = Math.max(0, d.monthly_cap - d.rewarded_this_month);
  const each = d.invitee_credits === d.inviter_credits ? `你們各拿 ${fmtN(d.inviter_credits)} 點`
    : `朋友拿 ${fmtN(d.invitee_credits)} 點、你拿 ${fmtN(d.inviter_credits)} 點`;
  box.append(...[
    h("div", { class: "srow col" },
      h("span", null, "我的邀請連結"),
      h("p", { class: "faint", style: "margin:0;font-size:.85rem" },
        `朋友用你的連結註冊，或註冊後填你的邀請碼；朋友完成第一場模擬面試後，${each}。贈點一年內有效。`),
      h("div", { class: "inv-code" },
        h("b", null, d.code),
        h("button", { class: "btn out sm", type: "button", onclick: () => copyText(d.code, "已複製邀請碼") }, icon("copy", 14), "複製邀請碼"),
        h("button", { class: "btn pri sm", type: "button", onclick: () => copyText(d.link, "已複製邀請連結") }, icon("link", 14), "複製連結")),
      h("p", { class: "faint", style: "margin:0;font-size:.82rem" },
        `已邀請 ${d.invited} 人${d.pending ? `（${d.pending} 人還沒完成第一場面試）` : ""}・共拿到 ${fmtN(d.earned)} 點・這個月還能拿 ${capLeft} 次獎勵（每月最多 ${d.monthly_cap} 次）`)),
    h("div", { class: "srow col" },
      h("span", null, "填邀請碼或活動碼"),
      form,
      h("p", { class: "faint", style: "margin:0;font-size:.82rem" }, d.can_enter_invite_code
        ? `朋友的邀請碼要在 ${fmtDay(d.invite_code_deadline)} 前填，只能填一次；活動碼隨時可以兌換。`
        : "你已經填過邀請碼或已超過填寫期限；活動碼仍然可以兌換。")),
    d.redeemed.length ? h("div", { class: "srow col" },
      h("span", null, "兌換紀錄"),
      h("ul", { class: "inv-list" }, d.redeemed.map((r) => h("li", null,
        h("span", null, `${r.kind === "promo" ? "活動碼" : "邀請碼"} ${r.code}`),
        h("span", { class: "faint" }, r.status === "pending"
          ? `完成第一場面試後拿 ${fmtN(d.invitee_credits)} 點・${fmtDay(r.created_at)}`
          : `+${fmtN(r.credits)} 點・${fmtDay(r.created_at)}`))))) : null,
  ].filter(Boolean));
}

function deleteAccount() {
  const hasPw = S.me.user.has_password;
  const pw = hasPw ? h("input", { class: "inp", type: "password", placeholder: "輸入密碼確認", "aria-label": "密碼", autocomplete: "current-password" })
    : h("input", { class: "inp", type: "text", placeholder: "輸入 DELETE 確認", "aria-label": "確認文字", autocomplete: "off" });
  const err = h("div", { class: "form-err", role: "alert", style: "margin-top:8px" });
  openModal({ title: "刪除帳號？", cls: "sm", body: [
    h("p", { class: "muted", style: "margin-bottom:12px" }, "帳號、履歷、面試紀錄與錄音都會刪除，無法復原。"), pw, err,
    h("div", { class: "row", style: "justify-content:flex-end;margin-top:18px" },
      h("button", { class: "btn out", type: "button", onclick: closeModal }, "取消"),
      h("button", { class: "btn pri danger", type: "button", onclick: async () => {
        if (!hasPw && pw.value.trim() !== "DELETE") { err.textContent = "請輸入 DELETE"; return; }
        try { await del("/me", hasPw ? { password: pw.value } : { confirm: "DELETE" }); location.hash = ""; location.reload(); } catch (e) { err.textContent = e.message; }
      } }, "刪除帳號")),
  ] });
  pw.focus();
}

/** onChanged：設定改變時通知目前頁面重繪（例如新面試頁的預設值、履歷選單）。 */
export function openSettings(tab = "general", { onChanged } = {}) {
  if (requireLogin(tab === "resume" ? "登入後就能上傳履歷，Ava 會針對你寫的專案追問細節。" : "")) return;
  if (onChanged) changed = onChanged;
  // 設定已經開著：只換分頁內容，不重開對話框（重開會重播淡入動畫，切換時整個閃一下）
  const open = document.getElementById("scrim");
  if (open?._settings) { open._settings(tab); return; }

  const body = h("div", { class: "set-body" });
  const tabs = TABS.map(([k, n, ic]) => h("button", { type: "button", dataset: { tab: k }, onclick: () => show(k) }, icon(ic), n));
  let seq = 0;
  function show(k) {
    current = k;
    for (const b of tabs) {
      const on = b.dataset.tab === k;
      b.classList.toggle("on", on);
      on ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current");
      // 手機上分頁列可以橫向捲動：選到的分頁要整個看得到（等對話框排好版再捲）
      if (on) requestAnimationFrame(() => { const nav = b.parentElement; if (nav.scrollWidth > nav.clientWidth) nav.scrollLeft = b.offsetLeft - (nav.clientWidth - b.offsetWidth) / 2; });
    }
    const my = ++seq;
    const fill = { resume: (box) => resume(box, () => openSettings("resume")), mcp, profile: personal, invite }[k];
    if (!fill) { replace(body, k === "account" ? account() : general()); body.scrollTop = 0; return; }
    // 要等伺服器的分頁：先畫在畫面外，好了再一次換上；超過 200ms 才顯示「載入中」，快的時候就不會閃
    const box = h("div");
    const slow = setTimeout(() => { if (my === seq) replace(body, h("div", { class: "center-load" }, "載入中⋯")); }, 200);
    fill(box).then(() => {
      if (my !== seq) return;     // 等待期間又換了分頁
      replace(body, ...box.childNodes);
      body.scrollTop = 0;
    }).catch((e) => { if (my === seq) errorToast(e); }).finally(() => clearTimeout(slow));
  }
  const s = openModal({ title: "設定", cls: "set-modal", bodyStyle: "padding:0", onClose: () => { current = null; },
    body: [h("div", { class: "set" }, h("nav", { class: "set-tabs", "aria-label": "設定分類" }, tabs), body)] });
  s._settings = show;
  show(tab);
}

export function setSettingsListener(fn) { changed = fn; }
