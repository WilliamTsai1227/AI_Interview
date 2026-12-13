// 職缺頁的共用頁首：職稱、公司、主要按鈕「練習這個職缺」，以及分頁（總覽／題庫／面試建議／報告）。
// 題庫（#questions/{id}）、面試建議（#prep/{id}）、報告（#targets/{id}/reports）都是同一個職缺頁的分頁。
import { patch } from "../api.js";
import { h, icon, replace } from "../dom.js";
import { renderSide } from "../shell.js";
import { fmtDay, loadTargets, pickTarget } from "../store.js";
import { errorToast, toast } from "../ui.js";

// 頁面重畫時可能拿到舊的 t（例如題庫頁每次重畫都複製一份），以最後一次切換的結果為準
const appliedNow = new Map();

/** 「已應徵」切換按鈕：使用者自己標記有沒有投遞這個職缺，記下應徵日期。 */
function appliedButton(t) {
  const btn = h("button", { class: "btn out", type: "button" });
  let busy = false;
  const draw = () => {
    const at = appliedNow.has(t.id) ? appliedNow.get(t.id) : t.applied_at;
    btn.className = `btn out applied${at ? " on" : ""}`;
    btn.setAttribute("aria-pressed", at ? "true" : "false");
    btn.title = at ? "點一下取消「已應徵」" : "投遞履歷後標記，方便追蹤進度";
    replace(btn, icon(at ? "check" : "plus"), at ? `已應徵・${fmtDay(at)}` : "標示已應徵");
  };
  btn.onclick = async () => {
    if (busy) return;
    const was = appliedNow.has(t.id) ? appliedNow.get(t.id) : t.applied_at;
    busy = true; btn.disabled = true;
    try {
      const r = await patch(`/targets/${t.id}`, { applied: !was });
      t.applied_at = r.applied_at;
      appliedNow.set(t.id, r.applied_at);
      draw();
      toast(r.applied_at ? "已標示為已應徵" : "已取消「已應徵」");
      await loadTargets().catch(() => {});
      renderSide();
    } catch (e) { errorToast(e); }
    busy = false; btn.disabled = false;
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

/** t：GET /targets/{id} 的結果；tab：目前分頁；extra：職稱下方要多放的東西（例如原文、網址連結）。 */
export function jobHead(t, tab, { extra } = {}) {
  const j = t.job;
  const n = t.question_set?.status === "preparing" ? null : t.question_set?.item_count;
  return h("div", { class: "jhd" },
    h("a", { class: "linkb", href: "#targets", style: "margin:0 0 14px -6px" }, icon("left", 14), "我的職缺"),
    h("div", { class: "jhd-top" },
      h("div", { class: "jhd-t" }, h("h1", null, j.title),
        h("div", { class: "muted" }, [j.company_name, j.location_text].filter(Boolean).join("・")), extra || null),
      h("div", { class: "jhd-act" }, appliedButton(t),
        h("a", { class: "btn pri", href: "#new", onclick: () => pickTarget(t.id) }, icon("mic"), "練習這個職缺"))),
    h("nav", { class: "tabs jtabs", "aria-label": "職缺內容" }, JOB_TABS(t.id, n).map(([k, label, href, cnt]) =>
      h("a", { href, class: tab === k ? "on" : "", "aria-current": tab === k ? "page" : null },
        label, cnt ? h("span", { class: "cnt" }, ` ${cnt}`) : null))));
}
