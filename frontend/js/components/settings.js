// 設定：一般／個人資料／履歷／預設題庫／連接 Notion（MCP 連接器）／帳號。
import { del, get, patch, post, put, uploadFile } from "../api.js";
import { h, icon, onEnter, replace, trackComposition } from "../dom.js";
import { renderSide, setTheme } from "../shell.js";
import { requireLogin } from "../guest.js";
import { fmtDay, fmtSize, LANGS, loadMe, loadResumes, MODES, PERSONAS, prefs, resumesFull, S } from "../store.js";
import { closeModal, confirmBox, errorToast, openModal, toast } from "../ui.js";
import { chooseNotionPage } from "./notion.js";
import { field, ghInput, listRepos, profileFields } from "./profile.js";
import { openResumePreview } from "./resumePreview.js";

const fmtPts = (n) => (Math.round((n || 0) * 10) / 10).toLocaleString();

// 「個人資料」和能力落差分析的補充資料是同一份（/career/profile），兩邊都能改
const TABS = [["general", "一般", "gear"], ["profile", "個人資料", "brief"], ["resume", "履歷", "file"], ["bank", "預設題庫", "book"], ["mcp", "連接 Notion", "link"], ["account", "帳號", "user"]];
let current = "general";
let bankDirty = false;      // 預設題庫改過：關掉設定時重畫目前頁面（新面試、職缺題庫會顯示題數）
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

// 預設題庫：每個職缺都想練的題目。可以加到全部職缺、新增職缺時自動加入，開始面試時也能只練這些題目
async function bankTab(box) {
  let data = await get("/me/questions");
  let editing = null, busy = false;
  const root = h("div");      // 之後只重畫 root：分頁內容換上畫面後 root 還是同一個元素
  box.append(root);
  async function act(fn, ok) {
    if (busy) return;
    busy = true;
    try { const r = await fn(); data = await get("/me/questions"); const msg = typeof ok === "function" ? ok(r) : ok; if (msg) toast(msg); bankDirty = true; }
    catch (e) { errorToast(e); }
    busy = false;
    draw();
  }
  // 一次輸入一題，按 Enter 加入；輸入框留著焦點，可以接著打下一題。貼上多行文字時一次加入多題
  const inp = trackComposition(h("input", { class: "inp", maxlength: 500, enterkeyhint: "done", "aria-label": "新增一題預設題目",
    placeholder: "輸入一題，按 Enter 加入" }));
  const save = (lines, keep = "") => {
    act(() => post("/me/questions", { texts: lines }), (r) => {
      inp.value = keep;
      if (lines.length === 1) return r.added ? null : "這題已經在預設題庫裡了";
      return `已新增 ${r.added} 題${r.skipped ? `（${r.skipped} 題重複，已略過）` : ""}`;
    }).then(() => inp.focus());
  };
  const add = () => {
    const v = inp.value.trim();
    if (!v) { inp.focus(); return; }
    save([v]);
  };
  inp.addEventListener("keydown", onEnter(add, { allowShift: false }));
  inp.addEventListener("paste", (e) => {
    const lines = (e.clipboardData?.getData("text") || "").split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
    if (lines.length < 2) return;       // 一行的照一般貼上
    e.preventDefault();
    save(lines, inp.value);
  });
  const move = (i, d) => {
    const ids = data.items.map((q) => q.id);
    [ids[i], ids[i + d]] = [ids[i + d], ids[i]];
    act(() => put("/me/questions/order", { item_ids: ids })).then(() => root.querySelector(`[data-bq="${ids[i + d]}"] [data-mv="${d}"]`)?.focus());
  };
  function row(q, i, n) {
    if (editing === q.id) {
      const inp = trackComposition(h("textarea", { class: "inp", rows: 2, value: q.text, "aria-label": "題目內容" }));
      const save = () => {
        const v = inp.value.trim();
        if (!v) { toast("題目內容不能是空的"); return; }
        editing = null;
        act(() => patch(`/me/questions/${q.id}`, { text: v }), "已儲存");
      };
      inp.addEventListener("keydown", onEnter(save));
      setTimeout(() => inp.focus());
      return h("div", { class: "bq-row" }, h("span", { class: "no" }, i + 1), h("div", { class: "bd" }, inp,
        h("div", { class: "row", style: "margin-top:6px" }, h("button", { class: "btn pri sm", type: "button", onclick: save }, "儲存"),
          h("button", { class: "btn ghost sm", type: "button", onclick: () => { editing = null; draw(); } }, "取消"))));
    }
    return h("div", { class: "bq-row", dataset: { bq: q.id } }, h("span", { class: "no" }, i + 1), h("div", { class: "bd" }, q.text),
      h("div", { class: "ops" },
        h("button", { class: "ib sm", type: "button", "aria-label": "往上移", dataset: { mv: "-1" }, disabled: i === 0, onclick: () => move(i, -1) }, icon("arrUp")),
        h("button", { class: "ib sm", type: "button", "aria-label": "往下移", dataset: { mv: "1" }, disabled: i === n - 1, onclick: () => move(i, 1) }, icon("arrDn")),
        h("button", { class: "ib sm", type: "button", "aria-label": "編輯", onclick: () => { editing = q.id; draw(); } }, icon("pencil")),
        h("button", { class: "ib sm", type: "button", "aria-label": "刪除", onclick: async () => {
          if (await confirmBox({ title: "從預設題庫刪除這一題？", text: "已經加到職缺題庫裡的這一題不會被刪除。", ok: "刪除", danger: true })) {
            act(() => del(`/me/questions/${q.id}`), "已刪除");
          }
        } }, icon("trash"))));
  }
  async function applyAll() {
    const n = (S.targets || []).length;
    if (!n) { toast("還沒有職缺；之後新增職缺時，可以讓預設題庫自動加入"); return; }
    if (!(await confirmBox({ title: `加到全部 ${n} 個職缺？`, text: "每個職缺的題庫都會加入這些題目，排在 Ava 出的題目前面；已經有的題目會跳過。",
      ok: "加入" }))) return;
    act(() => post("/me/questions/apply", {}), (r) => r.added ? `已把 ${r.added} 題加到 ${r.targets} 個職缺` : "每個職缺都已經有這些題目了");
  }
  function draw() {
    const items = data.items;
    replace(root,
      h("p", { class: "faint", style: "margin:12px 0 0" }, "每個職缺都想練的題目（例如自我介紹、離職原因）放這裡，就不用每個職缺重複輸入。開始面試時選「預設題庫」，就能只練這些題目。"),
      h("div", { class: "bq-list" }, items.length ? items.map((q, i) => row(q, i, items.length))
        : h("p", { class: "muted", style: "padding:10px 0" }, "還沒有題目。在下面一題一題加入你常被問到的題目。")),
      h("div", { class: "bq-add" }, inp, h("button", { class: "btn pri sm", type: "button", onclick: add }, icon("plus"), "加入")),
      h("p", { class: "faint", style: "margin:6px 0 0;font-size:.84rem" }, "已經準備好一串題目？直接貼上，每行會變成一題（一次最多 20 題）"),
      h("label", { class: "srow", style: "cursor:pointer" },
        h("span", null, "新增職缺時自動加入", h("span", { class: "faint", style: "display:block;font-size:.84rem" }, "之後新增的職缺，題庫裡會先放好這些題目")),
        h("input", { type: "checkbox", checked: data.auto_apply, "aria-label": "新增職缺時自動加入預設題庫",
          onchange: (e) => act(() => put("/me/questions/auto-apply", { on: e.target.checked }), e.target.checked ? "之後新增的職缺會自動加入預設題庫" : "已關閉自動加入") })),
      items.length ? h("div", { class: "srow" },
        h("span", null, "加到現有的職缺", h("span", { class: "faint", style: "display:block;font-size:.84rem" }, "也可以在職缺的「題庫」分頁，只加到那個職缺")),
        h("button", { class: "btn out sm", type: "button", onclick: applyAll }, "加到全部職缺")) : null);
  }
  draw();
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
    h("div", { class: "srow" }, h("span", null, "方案"),
      h("span", { class: "sv" }, [me.membership?.plan_name || (me.user.plan === "pro" ? "Plus" : "Free"),
        me.usage.interviews_limit == null ? null : `本月剩 ${Math.max(0, me.usage.interviews_limit - me.usage.interviews_used)} 場面試`,
        me.usage.live_max_minutes === 0 ? "不含 Live 對談" : me.usage.live_max_minutes ? `Live 對談最長 ${me.usage.live_max_minutes} 分鐘` : null,
        me.membership?.plan_expires_at ? `${fmtDay(me.membership.plan_expires_at)} 到期` : null].filter(Boolean).join("・")),
      h("button", { class: "btn out sm", type: "button", onclick: () => import("./pricing.js").then((m) => m.openPricing()) },
        me.membership?.plan && me.membership.plan !== "free" ? "續購／升級" : "升級方案")),
    // 點數：1 點約等於 NT$1 的 AI 成本；每月點數用完才扣加購點數
    h("div", { class: "srow" }, h("span", null, "本月點數"),
      h("span", { class: "sv" }, me.usage.credits_limit == null ? "不限"
        : [`剩 ${fmtPts(me.usage.credits_remaining)} 點（每月 ${fmtPts(me.usage.credits_limit)} 點）`,
          me.usage.bonus_credits > 0 ? `含加購 ${fmtPts(me.usage.bonus_credits)} 點` : null,
          me.membership?.resets_at ? `${fmtDay(me.membership.resets_at)} 重置` : null].filter(Boolean).join("・"))),
    h("div", { class: "srow" }, h("span", null, "刪除所有面試紀錄與錄音"),
      h("button", { class: "btn out sm danger", type: "button", onclick: async () => {
        if (!(await confirmBox({ title: "刪除所有面試紀錄？", text: "所有面試報告、逐字稿和錄音都會刪除，無法復原。", ok: "全部刪除", danger: true }))) return;
        try { const r = await del("/me/interviews", { confirm: "DELETE" }); toast(`已刪除 ${r.deleted} 場面試`); await loadMe(); changed?.(); } catch (e) { errorToast(e); }
      } }, "全部刪除")),
    h("div", { class: "srow" }, h("span", null, "刪除帳號"),
      h("button", { class: "btn out sm danger", type: "button", onclick: () => deleteAccount() }, "刪除帳號")),
  ];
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
    const fill = { resume: (box) => resume(box, () => openSettings("resume")), mcp, profile: personal, bank: bankTab }[k];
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
  const s = openModal({ title: "設定", bodyStyle: "padding:0", onClose: () => {
    current = null;
    if (bankDirty && ["new", "questions"].includes(S.route)) import("../router.js").then((m) => m.rerender());
    bankDirty = false;
  },
    body: [h("div", { class: "set" }, h("nav", { class: "set-tabs", "aria-label": "設定分類" }, tabs), body)] });
  s._settings = show;
  show(tab);
}

export function setSettingsListener(fn) { changed = fn; }
