// 訪客模式：從產品介紹頁按「立即體驗」進來，沒登入也能先看畫面、看導覽和功能介紹；
// 真的要用功能（加入職缺、上傳履歷、開始面試⋯）時才跳出登入框，登入後留在原本的畫面繼續。
import { setAuthGate } from "./api.js";
import { h, icon } from "./dom.js";
import { S } from "./store.js";
import { closeModal, openModal } from "./ui.js";

const PENDING_JD = "pending-jd";     // 訪客貼好職缺按「加入」→ 登入後自動幫他加入
let onLogin = async () => {};

export const isGuest = () => !!S.guest;

/** 進入訪客模式。onDone：登入或註冊成功後要做的事（main.js 重新載入資料、重畫目前畫面）。 */
export function startGuest(onDone) {
  onLogin = onDone;
  S.guest = true;
  S.me = { user: { id: null, display_name: "訪客", email: "" }, features: {}, preferences: {}, membership: null };
  S.targets = [];
  S.resumes = [];
  // 訪客的背景讀取（GET）直接當成沒資料；其他請求都是使用者按了按鈕，打開登入框
  setAuthGate((method) => {
    if (!S.guest) return false;
    if (method !== "GET") openLogin();
    return true;
  });
}

/** 功能入口呼叫：是訪客就打開登入框並回傳 true（呼叫端直接 return）。 */
export function requireLogin(reason) {
  if (!S.guest) return false;
  openLogin({ reason });
  return true;
}

/** 打開登入框。mode：login／register；reason：說明登入後可以做什麼。 */
export async function openLogin({ reason, mode } = {}) {
  if (document.querySelector(".login-pop")) return;
  const { renderLogin } = await import("./pages/login.js");
  const body = h("div");
  const s = openModal({ cls: "sm login-pop", body: [body],
    head: h("div", { class: "mhead" }, h("span"), h("button", { class: "ib", type: "button", "aria-label": "關閉", onclick: () => closeModal() }, icon("x"))) });
  s.querySelector(".modal").setAttribute("aria-label", "登入或註冊");
  await renderLogin(body, async () => {
    closeModal({ restore: false });
    S.guest = false;
    await onLogin();
  }, { modal: true, reason, mode });
}

/** 訪客在「貼上新職缺」按了加入：先記下來，登入後自動加入。 */
export function savePendingJd(text, url) {
  try { sessionStorage.setItem(PENDING_JD, JSON.stringify({ text, url })); } catch { /* 無痕模式：登入後要再貼一次 */ }
}
export function takePendingJd() {
  try {
    const v = sessionStorage.getItem(PENDING_JD);
    sessionStorage.removeItem(PENDING_JD);
    return v ? JSON.parse(v) : null;
  } catch { return null; }
}
