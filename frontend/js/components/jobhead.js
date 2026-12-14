// 職缺頁的共用頁首：職稱、公司、主要按鈕「練習這個職缺」，以及分頁（總覽／題庫／面試建議／報告）。
// 題庫（#questions/{id}）、面試建議（#prep/{id}）、報告（#targets/{id}/reports）都是同一個職缺頁的分頁。
import { patch } from "../api.js";
import { h, icon, replace } from "../dom.js";
import { renderSide } from "../shell.js";
import { APP_STATUS, fmtDay, loadTargets, pickTarget } from "../store.js";
import { errorToast, openMenu, toast } from "../ui.js";

// 頁面重畫時可能拿到舊的 t（例如題庫頁每次重畫都複製一份），以最後一次切換的結果為準
const latest = new Map();

/** 應徵進度按鈕：點開選單選「未應徵／已應徵／面試中／錄取／未錄取」，記錄日期。 */
function statusButton(t) {
  const btn = h("button", { class: "btn out appst", type: "button", "aria-haspopup": "menu" });
  const cur = () => (latest.has(t.id) ? latest.get(t.id) : t.application) || {};
  const draw = () => {
    const a = cur(), st = APP_STATUS[a.status];
    btn.className = `btn out appst${st ? ` st-${a.status}` : ""}`;
    btn.title = st ? `第一次應徵：${fmtDay(a.applied_at)}・點一下更新進度` : "記錄這個職缺的應徵進度";
    replace(btn, icon(st ? st.icon : "plus"), st ? `${st.name}・${fmtDay(a.updated_at)}` : "應徵進度", icon("chev"));
  };
  const pick = async (v) => {
    if (v === (cur().status || "none")) return;
    btn.disabled = true;
    try {
      const r = await patch(`/targets/${t.id}`, { application_status: v });
      t.application = r.application;
      latest.set(t.id, r.application);
      draw();
      toast(APP_STATUS[v] ? `已更新為「${APP_STATUS[v].name}」` : "已改回未應徵");
      await loadTargets().catch(() => {});
      renderSide();
    } catch (e) { errorToast(e); }
    btn.disabled = false;
  };
  btn.onclick = () => {
    const now = cur().status || "none";
    openMenu(btn, [
      { title: "應徵進度" },
      ...Object.entries(APP_STATUS).map(([v, s]) => ({ icon: s.icon, label: s.name, sub: s.sub, v, checked: now === v })),
      { sep: true },
      { icon: "redo", label: "未應徵", sub: "清除應徵紀錄", v: "none", checked: now === "none" },
    ], pick);
  };
  draw();
  return btn;
}

export const JOB_TABS = (tid, n) => [
  ["overview", "總覽", `#targets/${tid}`],
  ["questions", "題庫", `#questions/${tid}`, n],
  ["prep", "面試建議", `#prep/${tid}`],
  ["reports", "報告", `#targets/${tid}/reports`],
];

/** 有職缺網址就放「原始職缺」按鈕，在新分頁打開 104、CakeResume 或公司官網上的原始頁面（只接受 http/https） */
function sourceLink(j) {
  if (!j.source_url || !/^https?:\/\//i.test(j.source_url)) return null;
  return h("a", { class: "btn out", href: j.source_url, target: "_blank", rel: "noopener noreferrer",
    title: "在新分頁打開這個職缺的原始網頁", "aria-label": "前往原始職缺頁（在新分頁開啟）" }, "原始職缺 ↗");
}

/** t：GET /targets/{id} 的結果；tab：目前分頁；extra：職稱下方要多放的東西（例如原文、網址連結）。 */
export function jobHead(t, tab, { extra } = {}) {
  const j = t.job;
  const n = t.question_set?.status === "preparing" ? null : t.question_set?.item_count;
  return h("div", { class: "jhd" },
    h("a", { class: "linkb", href: "#targets", style: "margin:0 0 14px -6px" }, icon("left", 14), "我的職缺"),
    h("div", { class: "jhd-top" },
      h("div", { class: "jhd-t" }, h("h1", null, j.title),
        h("div", { class: "muted" }, [j.company_name, j.location_text].filter(Boolean).join("・")), extra || null),
      h("div", { class: "jhd-act" }, sourceLink(j), statusButton(t),
        h("a", { class: "btn pri", href: "#new", onclick: () => pickTarget(t.id) }, icon("mic"), "練習這個職缺"))),
    h("nav", { class: "tabs jtabs", "aria-label": "職缺內容" }, JOB_TABS(t.id, n).map(([k, label, href, cnt]) =>
      h("a", { href, class: tab === k ? "on" : "", "aria-current": tab === k ? "page" : null },
        label, cnt ? h("span", { class: "cnt" }, ` ${cnt}`) : null))));
}
