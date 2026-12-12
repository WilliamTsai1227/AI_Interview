// 個人資料欄位（自我介紹、經歷補充、GitHub 帳號、求職意向）：設定「個人資料」與能力落差分析共用，
// 存在同一份 /career/profile，改一邊另一邊就看得到，不用每次重填。
import { get } from "../api.js";
import { h, replace } from "../dom.js";
import { fmtDay } from "../store.js";

export const WORK_MODES = [["onsite", "進辦公室"], ["hybrid", "混合辦公"], ["remote", "完全遠端"]];
const split = (s) => s.split(/[,，、\n]/).map((x) => x.trim()).filter(Boolean);

// 欄位內有按鈕時不能用 <label>：點擊會被轉給第一個按鈕，造成誤觸（例如工作型態無法複選）
export const field = (label, hint, el) => h(/^(INPUT|TEXTAREA)$/.test(el.tagName) ? "label" : "div", { class: "cfield" },
  h("span", { class: "k" }, label, hint ? h("small", null, hint) : null), el);

// ---------- GitHub ----------
export const ghUrl = (owner, repo) => `https://github.com/${owner}/${repo}`;
/** github.com/owner[/repo] → { owner, repo }；不是 GitHub 網址回傳 null。 */
export function ghParse(text) {
  const m = String(text || "").trim().match(/^(?:https?:\/\/)?(?:www\.)?github\.com\/([A-Za-z0-9-]{1,39})(?:\/([A-Za-z0-9._-]{1,100}?))?(?:\.git)?\/?(?:[?#].*)?$/i);
  return m ? { owner: m[1], repo: m[2] || null } : null;
}
const repoCache = new Map();      // 帳號 → 公開 repo 清單（同一次瀏覽不重複打 GitHub，後端有限流）
/** 列出 GitHub 帳號的公開 repo（不含 fork）：{ owner, repos, max }。 */
export function listRepos(owner) {
  const k = owner.trim().toLowerCase();
  if (!repoCache.has(k)) {
    repoCache.set(k, get(`/resume-revisions/github-repos?owner=${encodeURIComponent(owner.trim())}`)
      .catch((e) => { repoCache.delete(k); throw e; }));
  }
  return repoCache.get(k);
}
export const repoSub = (x) => [x.description, [x.language, x.stars ? `★ ${x.stars}` : null, x.pushed_at ? `${fmtDay(x.pushed_at)} 更新` : null]
  .filter(Boolean).join("・")].filter(Boolean).join("　");

export function ghInput(value) {
  return h("input", { class: "inp", maxlength: 200, autocomplete: "off", spellcheck: "false", "aria-label": "GitHub 帳號",
    placeholder: "例如 octocat 或 github.com/octocat", value: value || "" });
}

// ---------- 自我介紹、經歷補充、求職意向 ----------
/** p：GET /career/profile。回傳畫面區塊與 read()（讀出要 PUT 的欄位）。 */
export function profileFields(p) {
  const f = {
    intro: h("textarea", { class: "inp", rows: 4, maxlength: 3000, placeholder: "用幾句話介紹你自己：背景、擅長的事、想往哪個方向發展" }, p.self_intro),
    exp: h("textarea", { class: "inp", rows: 3, maxlength: 3000, placeholder: "履歷以外的經歷：side project、社群、志工、自學課程⋯" }, p.experience_note),
    salary: h("input", { class: "inp", type: "number", inputmode: "numeric", min: 0, step: 1000, placeholder: "例如 70000", "aria-label": "期望薪資（最低）", value: p.salary_min ?? "" }),
    period: p.salary_period || "month",
    roles: h("input", { class: "inp", placeholder: "例如：後端工程師、資料分析師（用逗號分隔）", value: (p.roles || []).join("、") }),
    ind: h("input", { class: "inp", placeholder: "例如：金融科技、電商、遊戲", value: (p.industries || []).join("、") }),
    duties: h("textarea", { class: "inp", rows: 2, maxlength: 1000, placeholder: "例如：想做後端 API 與資料處理，少一點行政" }, p.duties_pref),
    hours: h("input", { class: "inp", maxlength: 200, placeholder: "例如：彈性上下班、不常加班", value: p.work_hours }),
    loc: h("input", { class: "inp", placeholder: "例如：台北市、新北市", value: (p.locations || []).join("、") }),
    modes: new Set(p.work_modes || []),
  };
  const periodSeg = h("div", { class: "seg" });
  const drawPeriod = () => replace(periodSeg, [["month", "月薪"], ["year", "年薪"]].map(([k, n]) =>
    h("button", { type: "button", class: f.period === k ? "on" : "", onclick: () => { f.period = k; drawPeriod(); } }, n)));
  drawPeriod();
  const modeRow = h("div", { class: "row" });
  const drawModes = () => replace(modeRow, WORK_MODES.map(([k, n]) =>
    h("button", { type: "button", class: `pill${f.modes.has(k) ? " on" : ""}`, "aria-pressed": String(f.modes.has(k)),
      onclick: () => { f.modes.has(k) ? f.modes.delete(k) : f.modes.add(k); drawModes(); } }, n)));
  drawModes();
  return {
    about: [field("自我介紹", "", f.intro), field("經歷補充", "", f.exp)],
    wish: [h("div", { class: "sub-h" }, "想找什麼樣的工作"),
      field("想做的職務", "", f.roles), field("產業", "", f.ind), field("希望的工作內容", "", f.duties),
      h("div", { class: "cgrid" },
        field("期望薪資（最低）", "", h("div", { class: "row", style: "flex-wrap:nowrap" }, f.salary, periodSeg)),
        field("工時偏好", "", f.hours)),
      field("地點", "", f.loc), field("工作型態", "可複選，不選＝不限", modeRow)],
    read: () => ({
      self_intro: f.intro.value, experience_note: f.exp.value,
      salary_min: f.salary.value ? Number(f.salary.value) : null, salary_period: f.period,
      industries: split(f.ind.value), roles: split(f.roles.value), duties_pref: f.duties.value,
      work_hours: f.hours.value, locations: split(f.loc.value), work_modes: [...f.modes],
    }),
  };
}

/** 摘要：已經填了哪些（讓使用者知道 Ava 會一起參考）。 */
export const profileFilled = (p) => [p.self_intro && "自我介紹", p.experience_note && "經歷補充",
  p.github_username && `GitHub ${p.github_username}`,
  (p.portfolio_links || []).length && `作品集 ${p.portfolio_links.length} 個連結`,
  ((p.roles || []).length || (p.industries || []).length || p.salary_min || (p.locations || []).length) && "求職意向"].filter(Boolean);
