// 進入點：恢復登入 → 載入 /me → 側欄與路由。沒登入就用訪客模式進來（guest.js），要用功能時才跳登入框。
import { get, post, setLoggedOutHandler, setToken, tryRestoreSession } from "./api.js";
import { mountAssistant } from "./components/assistant.js";
import { openJd } from "./components/jd.js";
import { openWallet } from "./components/wallet.js";
import { openSearch } from "./components/search.js";
import { openSettings } from "./components/settings.js";
import { adoptGuestTours, resetTours, startTour } from "./components/tour.js";
import { WELCOME } from "./components/tours.js";
import { $, icon, replace } from "./dom.js";
import { openLogin, requireLogin, startGuest, takePendingJd } from "./guest.js";
import { resumeImport } from "./components/importer.js";
import { route, startRouter } from "./router.js";
import { loadMe, loadTargets, S } from "./store.js";
import { applyTheme, closeDrawer, isDark, mobile, renderSide, setCollapsed, setTheme, syncSideToggle } from "./shell.js";
import { closeMenu, closeModal, openMenu, toast } from "./ui.js";

async function logout() {
  try { await post("/auth/logout"); } catch { /* ignore */ }
  setToken(null);
  location.hash = "";
  location.reload();
}

function bindShell() {
  replace($("#brand"), icon("brand"), "AI Interview");
  replace($("#sSearch"), icon("search"));
  replace($("#sClose"), icon("side"));
  replace($("#hOpen"), icon("side"));
  replace($("#hNew"), icon("edit"));
  $("#sClose").onclick = () => (mobile() ? closeDrawer() : setCollapsed(!$("#app").classList.contains("collapsed")));
  $("#hOpen").onclick = () => (mobile() ? $("#app").classList.add("open") : setCollapsed(false));
  matchMedia("(max-width:768px)").addEventListener("change", syncSideToggle);
  $("#backdrop").onclick = closeDrawer;
  $("#sSearch").onclick = () => { closeDrawer(); if (!requireLogin("登入後就能搜尋你的面試紀錄和職缺。")) openSearch(); };
  replace($("#hLogin"), "登入");
  $("#hLogin").onclick = () => openLogin();
  $("#themeBtn").onclick = () => setTheme(isDark() ? "light" : "dark");
  // 鍵盤使用者：不用每頁先 Tab 過整個側欄（網址用 # 切頁，所以用按鈕而不是 <a href="#main">）
  $("#skipBtn").onclick = () => $("#view").focus();
  $("#meBtn").onclick = (e) => (S.guest ? guestMenu(e.currentTarget) : openMenu(e.currentTarget, [
    { header: true, label: S.me.user.display_name, sub: S.me.user.email },
    { icon: "file", label: "履歷", v: "resume" },
    { icon: "gear", label: "設定", v: "general" },
    { icon: "brief", label: "點數錢包", v: "pricing" },
    { icon: "gift", label: "邀請朋友", v: "invite" },
    { icon: "bulb", label: "使用教學", v: "tour" },
    { sep: true },
    { icon: isDark() ? "sun" : "moon", label: isDark() ? "切換為淺色" : "切換為深色", v: "theme" },
    { icon: "logout", label: "登出", v: "logout" },
  ], (v) => {
    closeDrawer();
    if (v === "theme") setTheme(isDark() ? "light" : "dark");
    else if (v === "tour") replayTour();
    else if (v === "logout") logout();
    else if (v === "pricing") openWallet();
    else openSettings(v);
  }, "up"));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { closeMenu(); closeModal(); }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); if (!requireLogin("登入後就能搜尋你的面試紀錄和職缺。")) openSearch(); }
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyTheme);
}

// 訪客的帳號選單：登入、註冊、看導覽、切換主題
function guestMenu(anchor) {
  openMenu(anchor, [
    { icon: "user", label: "登入", v: "login" },
    { icon: "plus", label: "註冊新帳號", v: "register" },
    { icon: "brief", label: "點數與價格", v: "pricing" },
    { icon: "bulb", label: "使用教學", v: "tour" },
    { sep: true },
    { icon: isDark() ? "sun" : "moon", label: isDark() ? "切換為淺色" : "切換為深色", v: "theme" },
    { icon: "left", label: "回到產品介紹", v: "landing" },
  ], (v) => {
    closeDrawer();
    if (v === "theme") setTheme(isDark() ? "light" : "dark");
    else if (v === "tour") replayTour();
    else if (v === "landing") location.href = "/landing";
    else if (v === "pricing") openWallet();
    else openLogin({ mode: v });
  }, "up");
}

// 帳號選單「使用教學」：清掉看過的紀錄，回到新面試頁從頭播放（其他畫面的導覽之後第一次進去也會再出現）
function replayTour() {
  resetTours();
  if ((location.hash || "#new") === "#new") startTour("welcome", WELCOME);
  else location.hash = "#new";
}

export async function boot() {
  applyTheme();
  keepInvite();
  setLoggedOutHandler(() => { toast("登入已過期，請重新登入"); setTimeout(() => location.reload(), 800); });
  const s = await tryRestoreSession();
  // 沒登入、直接打開首頁（網址沒有 #頁面 或 ?auth_error 之類的參數）→ 先看產品介紹；介紹頁的「立即體驗」會帶 #new 回來
  if (!s && location.pathname === "/" && !location.hash && !location.search) { location.replace("/landing"); return; }
  // 介紹頁的「登入」帶 #login 進來（router.js 處理）；Google 登入失敗會帶 ?auth_error 回來，登入框會顯示原因
  if (!s) startGuest(async () => { await enterApp(); toast("已登入"); });
  await enterApp();
  if (!s && new URLSearchParams(location.search).has("auth_error")) openLogin();
}

let shellBound = false;
async function enterApp() {
  $("#app").hidden = false;
  if (!shellBound) { bindShell(); startRouter(); shellBound = true; }
  $("#hLogin").hidden = !S.guest;
  if (!S.guest) {
    S.resumes = null;
    await Promise.all([loadMe(), loadTargets()]);
    adoptGuestTours();     // 當訪客時看過的導覽，登入後不用再看一次
  }
  applyTheme();
  const routed = route();
  mountAssistant();
  await routed;          // 等第一個畫面畫完，介紹頁帶來的職缺視窗才不會被換頁關掉
  mcpReturn();
  paymentReturn();
  landingJd();
  resumeImport();
  inviteReturn();
}

// 邀請連結 /?invite=邀請碼：先記下來（訪客要先註冊或登入），登入後自動幫他填，不用再手動輸入
const INVITE_KEY = "ai-invite";
function keepInvite() {
  const q = new URLSearchParams(location.search);
  const code = (q.get("invite") || "").trim().slice(0, 40);
  if (!code) return;
  try { localStorage.setItem(INVITE_KEY, code); } catch { /* 無痕模式 */ }
  q.delete("invite");
  const rest = q.toString();
  history.replaceState(null, "", location.pathname + (rest ? `?${rest}` : "") + (location.hash || "#new"));
}

async function inviteReturn() {
  let code = null;
  try { code = localStorage.getItem(INVITE_KEY); } catch { return; }
  if (!code) return;
  if (S.guest) {
    toast("你收到朋友的邀請：註冊後就能拿到邀請獎勵點數");
    return;
  }
  try { localStorage.removeItem(INVITE_KEY); } catch { /* ignore */ }
  try {
    const r = await post("/me/redeem", { code });
    await loadMe();
    renderSide();
    toast(r.message);
  } catch (e) {
    // 已經填過、超過期限、填到自己的碼：不打擾；碼打錯才提示
    if (e.code === "CODE_NOT_FOUND") toast("邀請連結的邀請碼無效，可以到「邀請朋友」手動輸入");
  }
}

// 從產品介紹頁（/landing）貼了職缺：已登入就打開「新增職缺」並預先填好，使用者確認後才建立；
// 訪客直接跳登入框並先記下內容，登入後自動幫他加入，不用再貼一次
function landingJd() {
  const pending = S.guest ? null : takePendingJd();
  if (pending) { openJd({ text: pending.text, url: pending.url, submit: true }); return; }
  let text = null;
  try { text = sessionStorage.getItem("landing-jd"); sessionStorage.removeItem("landing-jd"); } catch { /* 無痕模式 */ }
  if (text) openJd({ text });
}

// 藍新付款後導回 /?payment=訂單編號：顯示結果一次後從網址移除。背景通知可能比導回晚到，處理中就等一下再查
async function paymentReturn() {
  const q = new URLSearchParams(location.search);
  const no = q.get("payment");
  if (!no || S.guest) return;
  history.replaceState(null, "", location.pathname + location.hash);
  if (no === "unknown") { toast("付款結果無法確認，請打開「點數錢包 → 使用紀錄」查看，或聯絡我們"); return; }
  toast("付款確認中⋯");
  for (let i = 0; i < 6; i++) {
    let o;
    try { o = await get(`/billing/orders/${encodeURIComponent(no)}`); } catch { break; }
    if (o.status === "paid") {
      await loadMe();
      renderSide();
      // 舊方案訂單等需要人工處理的：已付款但還沒入帳，不要說「已加入」
      if (o.failure_message) { toast(`付款成功，${o.failure_message}`); return; }
      openWallet({ success: o });
      return;
    }
    if (o.status === "failed") {
      toast(`付款沒有成功${o.failure_message ? `：${o.failure_message}` : ""}，可以再試一次`);
      openWallet();
      return;
    }
    await new Promise((r) => setTimeout(r, 1500));
  }
  toast("付款確認中，完成後點數會自動加入；可以到「點數錢包 → 使用紀錄」查看");
}

// MCP 連接器授權完成後，後端導回 /?mcp_connected=… 或 /?mcp_error=…；顯示一次後從網址移除
const MCP_ERRORS = { cancelled: "已取消連接", state: "連結已失效，請再試一次", failed: "連接失敗，請再試一次" };
function mcpReturn() {
  const q = new URLSearchParams(location.search);
  if (!q.has("mcp_connected") && !q.has("mcp_error")) return;
  history.replaceState(null, "", location.pathname + location.hash);
  toast(q.has("mcp_connected") ? "已連接 Notion" : (MCP_ERRORS[q.get("mcp_error")] || MCP_ERRORS.failed));
  openSettings("mcp");
}

boot();
