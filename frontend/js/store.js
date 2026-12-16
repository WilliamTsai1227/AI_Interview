// 全域狀態：目前使用者、目標職缺快取、介面偏好。伺服器才是真實來源，這裡只是快取。
import { get } from "./api.js";

export const MODES = { quick: { n: 3, min: 8, name: "快速", sub: "3 題・約 8 分鐘" }, standard: { n: 5, min: 15, name: "標準", sub: "5 題・約 15 分鐘" }, deep: { n: 8, min: 25, name: "深入", sub: "8 題・約 25 分鐘" } };
// 面試方式：依題目（逐題按麥克風作答）／ Live 對談（GPT-Live 自由對談，可以隨時插話）
export const VOICE_MODES = { scripted: { name: "依題目", sub: "照題庫一題一題問，按麥克風作答" }, live: { name: "Live 對談", sub: "像真人面試一樣自由對談、即時追問，可以隨時插話" } };
export const PERSONAS = { warm: { name: "溫和引導", sub: "適合第一次練習" }, real: { name: "真實模擬", sub: "像正式面試一樣" }, tough: { name: "壓力面試", sub: "會追問細節" } };
export const LANGS = { zh: "中文", en: "English", mixed: "中英混合" };
// 職缺的應徵進度（使用者自己記錄）；沒有狀態＝未應徵
export const APP_STATUS = {
  applied: { name: "已應徵", sub: "已經投遞履歷", icon: "check" },
  interviewing: { name: "面試中", sub: "收到面試邀請或正在面試", icon: "chat" },
  offer: { name: "錄取", sub: "拿到 offer", icon: "heart" },
  rejected: { name: "未錄取", sub: "沒有通過或已結束", icon: "x" },
};
export const CATS = ["自我介紹", "技術深度", "系統設計", "團隊合作", "情境題", "動機與規劃"];
export const DIFF = { basic: "基礎", medium: "中等", advanced: "進階" };
export const EST = { basic: 2, medium: 3, advanced: 4 };

export const S = {
  me: null,            // GET /me
  targets: null,       // GET /targets items
  resumes: null,       // GET /resumes items
  job: null,           // 新面試選的目標職缺 id
  resumeSel: undefined,
  theme: null,
  route: null,
};
try { S.theme = localStorage.getItem("ai-theme"); } catch { /* 無痕模式 */ }
try { S.job = localStorage.getItem("ai-last-target"); } catch { /* ignore */ }

export function pickTarget(id) {
  S.job = id;
  try { localStorage.setItem("ai-last-target", id); } catch { /* ignore */ }
}

/** 重抓 /me；抓到後通知側欄更新帳號與剩餘點數（呼叫端不用再自己 renderSide）。 */
export async function loadMe() {
  S.me = await get("/me");
  window.dispatchEvent(new Event("me:loaded"));
  return S.me;
}
export async function loadTargets() { S.targets = (await get("/targets")).items; return S.targets; }
export async function loadResumes() {
  const r = await get("/resumes");
  S.resumes = r.items;
  S.resumeMax = r.max;
  return S.resumes;
}
/** 履歷份數已達上限（每個帳號最多保留 S.resumeMax 份）。 */
export const resumesFull = () => !!S.resumeMax && (S.resumes || []).length >= S.resumeMax;

/** 功能開關（後端 FEATURE_* 環境變數，經 /me 回傳）。 */
export const feature = (name) => !!S.me?.features?.[name];
export const prefs = () => ({ default_length: "quick", default_persona: "real", default_language: "zh", default_voice_mode: "live", ...S.me?.preferences });
export const shortName = () => {
  const n = (S.me?.user?.display_name || "").trim();
  return n ? n.slice(-1) : "?";
};

const DT = new Intl.DateTimeFormat("zh-TW", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
const DAY = new Intl.DateTimeFormat("zh-TW", { year: "numeric", month: "numeric", day: "numeric" });
/** 11/21 21:16 */
export function fmtDate(iso) { return iso ? DT.format(new Date(iso)) : ""; }
/** 2026/11/21 */
export function fmtDay(iso) { return iso ? DAY.format(new Date(iso)) : ""; }
export function ago(iso) {
  if (!iso) return "";
  const days = Math.floor((Date.now() - new Date(iso)) / 86400000);
  return days <= 0 ? "今天" : days < 7 ? `${days} 天前` : `${Math.floor(days / 7)} 週前`;
}
export const fmtClock = (s) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
export const fmtSize = (b) => (b > 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.round(b / 1024)} KB`);

export function fuLabel(f) {
  if (!f) return "Ava 判斷（最多 1 次）";
  return f.mode === "none" ? "不追問" : f.mode === "fixed" ? `固定追問 ${f.count} 次`
    : f.mode === "planned" ? `預設追問 ${f.planned.length} 題` : `Ava 判斷（最多 ${f.count} 次）`;
}
export function fuExpected(f) {
  return !f ? 0.5 : f.mode === "fixed" ? f.count : f.mode === "planned" ? f.planned.length : f.mode === "adaptive" ? f.count / 2 : 0;
}
