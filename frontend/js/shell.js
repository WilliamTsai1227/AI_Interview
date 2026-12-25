// 外框：主題、側欄。給各頁面共用（避免頁面與 main.js 循環匯入）。
import { $, append, clear, h, icon, replace } from "./dom.js";
import { patch } from "./api.js";
import { APP_STATUS, feature, loadMe, loadTargets, S } from "./store.js";
import { closeModal, errorToast, openMenu, openModal, toast } from "./ui.js";

// ---------- 主題 ----------
// 預設淺色；「跟隨系統」要使用者自己選
export const isDark = () => S.theme === "dark" || (S.theme === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
export function applyTheme() {
  document.documentElement.setAttribute("data-theme", S.theme || "light");
  replace($("#themeBtn"), icon(isDark() ? "sun" : "moon"));
  // 手機網址列顏色跟著頁面背景（手動切換主題時 meta 的 media 條件不會跟著變）
  const bg = isDark() ? "#24251f" : "#f4f3ed";
  document.querySelectorAll('meta[name="theme-color"]').forEach((m) => m.setAttribute("content", bg));
}
export function setTheme(t) {
  S.theme = t;
  try { t ? localStorage.setItem("ai-theme", t) : localStorage.removeItem("ai-theme"); } catch { /* ignore */ }
  applyTheme();
}

// ---------- 側欄 ----------
// 側欄順序：開始面試、常用題目、面試報告、履歷健檢、能力落差分析 → 職缺（依最近練習排序）→ 職缺搜尋、管理後台
const JOB_ROUTES = new Set(["targets", "questions", "prep"]);
const MAX_JOBS = 6;
export const mobile = () => matchMedia("(max-width:768px)").matches;
export const closeDrawer = () => $("#app").classList.remove("open");

/** 收合鈕：桌機收合後側欄剩一條圖示窄欄，同一顆按鈕負責展開；手機是關閉抽屜。 */
export function syncSideToggle() {
  const rail = $("#app").classList.contains("collapsed") && !mobile();
  const btn = $("#sClose");
  btn.setAttribute("aria-label", rail ? "展開側邊欄" : "關閉側邊欄");
  btn.setAttribute("aria-expanded", String(!rail));
  btn.title = rail ? "展開側邊欄" : "";
}
export function setCollapsed(on) {
  $("#app").classList.toggle("collapsed", on);
  syncSideToggle();
}

const navItem = (id, label, ic, on) =>
  h("a", { class: `nav-i${on ? " on" : ""}`, href: `#${id}`, "aria-current": on ? "page" : null, title: label, onclick: closeDrawer }, icon(ic), h("span", { class: "t" }, label));

// 側欄偏好（只存在這台裝置）：職缺區展開、從側欄隱藏的職缺
// 職缺區預設收合（職缺多的時候側欄才不會很亂），使用者自己打開才展開。
// 欄位用 open 而不是舊的 folded：以前存的 folded:false 是當時的預設值，不代表使用者選過要展開
const SIDE_KEY = "ai-side";
function sidePrefs() {
  try {
    const { folded: _old, ...p } = JSON.parse(localStorage.getItem(SIDE_KEY) || "{}");
    return { open: false, hidden: [], ...p };
  } catch { return { open: false, hidden: [] }; }
}
// 正在看「全部職缺」：側欄的職缺有變（解析完、隱藏）時，列表頁也要跟著重畫
const refreshJobList = () => { if (S.route === "targets" && !S.routeArg) import("./router.js").then((m) => m.rerender()); };
function saveSidePrefs(p, { list = false } = {}) {
  try { localStorage.setItem(SIDE_KEY, JSON.stringify(p)); } catch { /* 無痕模式 */ }
  renderSide();
  if (list) refreshJobList();
}
/** 從側欄隱藏的職缺 id（職缺頁的「全部職缺」用來顯示與還原）。 */
export const hiddenJobs = () => new Set(sidePrefs().hidden);
export function showAllJobs() { saveSidePrefs({ ...sidePrefs(), hidden: [] }); }

// AI 還在解析使用者貼上的職缺時，側欄每 4 秒更新一次，解析完就換成真正的公司名稱和職稱
let parseTimer = null, parseTries = 0;
const parsing = (t) => t.job.source === "user" && ["pending", "parsing"].includes(t.job.parse_status);
function watchParsing() {
  if (S.guest || parseTimer || !(S.targets || []).some(parsing)) { if (!parseTimer) parseTries = 0; return; }
  if (++parseTries > 75) return;     // 約 5 分鐘還沒好就不再自動更新（背景工作可能卡住）
  parseTimer = setTimeout(async () => {
    parseTimer = null;
    const sig = () => (S.targets || []).map((t) => `${t.id}:${t.job.parse_status}`).join();
    const before = sig();
    try { await loadTargets(); } catch { /* 下一輪再試 */ }
    renderSide();
    if (sig() !== before) refreshJobList();
  }, 4000);
}

function renameJob(t) {
  const company = h("input", { class: "inp", value: t.job.company_name || "", maxlength: 120, "aria-label": "公司名稱" });
  const title = h("input", { class: "inp", value: t.job.title || "", maxlength: 120, "aria-label": "職稱" });
  const err = h("div", { class: "form-err", role: "alert", style: "margin-top:8px" });
  let saving = false;
  const save = async () => {
    const c = company.value.trim(), ti = title.value.trim();
    if (!c || !ti) { err.textContent = "公司名稱和職稱都要填"; return; }
    if (saving) return;
    saving = true;
    try {
      await patch(`/targets/${t.id}`, { job: { company_name: c, title: ti } });
      await loadTargets();
      closeModal();
      renderSide();
      toast("已重新命名");
      if (JOB_ROUTES.has(S.route) && S.routeArg === t.id) import("./router.js").then((m) => m.rerender());
      else refreshJobList();
    } catch (e) { err.textContent = e.message; }
    saving = false;
  };
  const enter = (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); save(); } };
  company.addEventListener("keydown", enter);
  title.addEventListener("keydown", enter);
  openModal({ title: "重新命名職缺", cls: "sm", body: [
    h("label", { class: "cfield", style: "margin-top:0" }, h("span", { class: "k" }, "公司名稱"), company),
    h("label", { class: "cfield" }, h("span", { class: "k" }, "職稱"), title), err,
    h("div", { class: "row", style: "justify-content:flex-end;margin-top:18px" },
      h("button", { class: "btn out", type: "button", onclick: () => closeModal() }, "取消"),
      h("button", { class: "btn pri", type: "button", onclick: save }, "儲存")),
  ] });
  company.focus();
  company.select();
}

function jobMenu(anchor, t) {
  const items = [];
  if (t.job.source === "user") items.push({ label: "重新命名", sub: "修改公司名稱和職稱", v: "rename", icon: "pencil" });
  items.push({ label: "從側欄隱藏", sub: "還是可以在「全部職缺」找到", v: "hide", icon: "eyeOff" });
  openMenu(anchor, items, (v) => {
    if (v === "rename") renameJob(t);
    else {
      const p = sidePrefs();
      saveSidePrefs({ ...p, hidden: [...new Set([...p.hidden, t.id])] }, { list: true });
      toast("已從側欄隱藏，可以到「全部職缺」重新顯示");
    }
  });
}

function recentFirst(tg) {
  const at = (t) => t.last_report?.ended_at || t.created_at || "";
  return [...tg].sort((a, b) => (at(b) > at(a) ? 1 : at(b) < at(a) ? -1 : 0));
}

export function renderSide() {
  const list = $("#sideList");
  clear(list);
  const act = S.me?.active_interview;
  if (act && S.route !== "chat") {
    const label = `${act.status === "paused" ? "面試暫停中" : "面試進行中"}・${act.voice_mode === "live" ? "Live 對談" : `第 ${act.current_main_no}/${act.total_main} 題`}`;
    append(list, [h("a", { class: "nav-live", href: `#chat/${act.id}`, title: `${label}・繼續`, onclick: closeDrawer },
      h("span", { class: "live-dot" }),
      h("span", { class: "t" }, label),
      h("span", { class: "faint" }, "繼續"))]);
  }
  list.append(navItem("new", "開始面試", "edit", S.route === "new" || S.route === "chat"));
  list.append(navItem("bank", "常用題目", "book", S.route === "bank"));
  list.append(navItem("report", "面試報告", "report", S.route === "report"));
  list.append(navItem("revise", "履歷健檢", "pencil", S.route === "revise"));
  list.append(navItem("career", "能力落差分析", "brief", S.route === "career"));

  // 職缺：可以收合整區、或把個別職缺從側欄隱藏（目前打開的職缺一定會顯示）
  const all = recentFirst(S.targets || []);
  const inJob = JOB_ROUTES.has(S.route) ? S.routeArg : null;
  const sp = sidePrefs();
  const hidden = new Set(sp.hidden.filter((id) => all.some((t) => t.id === id)));
  const tg = all.filter((t) => !hidden.has(t.id) || t.id === inJob);
  const shown = !sp.open ? tg.filter((t) => t.id === inJob) : tg.slice(0, MAX_JOBS);
  if (inJob && !shown.some((t) => t.id === inJob)) shown.push(...tg.filter((t) => t.id === inJob));
  const add = h("button", { class: "ib sm", type: "button", "aria-label": "新增職缺", title: "新增職缺", onclick: (e) => {
    const anchor = e.currentTarget;
    import("./components/jd.js").then(({ addTargetMenuItems, guestAddTarget, onAddTargetPick }) => {
      if (guestAddTarget()) { closeDrawer(); return; }
      openMenu(anchor, addTargetMenuItems(), (v) => { closeDrawer(); onAddTargetPick(v); });
    });
  } }, icon("plus"));
  const fold = h("button", { class: "side-fold", type: "button", "aria-expanded": String(sp.open), "aria-controls": "sideJobs",
    title: sp.open ? "收合職缺" : "展開職缺", onclick: () => saveSidePrefs({ ...sp, open: !sp.open }) },
    "職缺", icon("chev", 14));
  list.append(h("div", { class: `side-h side-grp${sp.open ? "" : " folded"}` }, fold, add));
  if (!all.length) list.append(h("button", { class: "nav-i nav-empty", type: "button", title: "貼上第一個職缺", onclick: () => { closeDrawer(); import("./components/jd.js").then((m) => m.openJd()); } },
    icon("plus"), h("span", { class: "t" }, "貼上第一個職缺")));
  const jobs = h("div", { id: "sideJobs" });
  list.append(jobs);
  for (const t of shown) {
    const on = inJob === t.id;
    const more = h("button", { class: "ib sm nav-more", type: "button", "aria-label": `${t.job.company_name} 的更多動作`, title: "重新命名、隱藏",
      onclick: (e) => jobMenu(e.currentTarget, t) }, icon("more", 16));
    jobs.append(h("div", { class: "nav-row" }, h("a", { class: `nav-i nav-job${on ? " on" : ""}`, href: `#targets/${t.id}`, "aria-current": on ? "page" : null, onclick: closeDrawer,
      title: `${t.job.company_name}・${t.job.title}`, oncontextmenu: (e) => { e.preventDefault(); jobMenu(more, t); } },
      h("span", { class: "jl", "aria-hidden": "true" }, (t.job.company_name || "?").slice(0, 1).toUpperCase()),
      h("span", { class: "t" }, h("span", null, t.job.company_name), h("small", null, t.job.title)),
      APP_STATUS[t.application?.status] ? h("span", { class: `ap st-${t.application.status}`, title: APP_STATUS[t.application.status].name,
        "aria-label": APP_STATUS[t.application.status].name }, icon(APP_STATUS[t.application.status].icon, 13)) : null), more));
  }
  if (all.length > shown.length) list.append(navItem("targets", `全部職缺（${all.length}）`, "target", S.route === "targets" && !S.routeArg));
  watchParsing();

  // 職缺搜尋（有開功能時）、管理後台：放在職缺下面，跟職缺區隔一段
  const extra = [feature("job_search") && navItem("jobs", "職缺搜尋", "search", S.route === "jobs"),
    S.me?.admin_console && navItem("admin", "管理後台", "lock", S.route === "admin")].filter(Boolean);
  if (extra.length) list.append(h("div", { class: "side-h", "aria-hidden": "true" }), ...extra);
  renderMe();
}

// 側欄左下角的帳號按鈕：名稱＋剩餘點數
function renderMe() {
  const btn = $("#meBtn");
  if (!btn) return;
  btn.title = S.guest ? "登入／註冊" : S.me?.user?.display_name || "";
  if (S.guest) {
    replace(btn, h("span", { class: "av" }, icon("user", 16)), h("span", null, h("b", null, "訪客"), h("small", null, "登入／註冊")));
    return;
  }
  const u = S.me?.user;
  replace(btn, h("span", { class: "av" }, (u?.display_name || "?").slice(-1)),
    h("span", null, h("b", null, u?.display_name || ""), h("small", null, sideCredits())));
}

// 剩餘點數自動刷新：任何地方重抓了 /me（me:loaded）、API 回應說這次扣／退了點數（credits:changed），
// 或切回這個分頁（背景工作失敗退點不會經過前端的請求，最多 30 秒查一次）
let creditsTimer = null;
let lastVisibleSync = 0;
function syncCredits() {
  clearTimeout(creditsTimer);
  creditsTimer = setTimeout(() => { if (S.me && !S.guest) loadMe().catch(() => {}); }, 300);
}
window.addEventListener("me:loaded", renderMe);
window.addEventListener("credits:changed", syncCredits);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible" || Date.now() - lastVisibleSync < 30000) return;
  lastVisibleSync = Date.now();
  syncCredits();
});

// 側欄帳號按鈕的副標：剩幾點（內部帳號顯示等級名稱）
function sideCredits() {
  const left = S.me?.usage?.credits_remaining;
  if (S.me?.membership?.unlimited || left == null) return S.me?.membership?.plan_name || "";
  return `剩 ${(Math.round(Math.max(0, left) * 10) / 10).toLocaleString()} 點`;
}
