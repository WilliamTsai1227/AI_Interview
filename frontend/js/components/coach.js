// 操作提示：畫面變暗、打亮一顆按鈕（外圈一閃一閃），旁邊跳出說明框，請使用者按它。
// 跟新手導覽（tour.js）不同：不擋操作，打亮的按鈕可以直接按；導覽或對話框開著時先藏起來，關掉後再出現。
// 例如 Live 面試官準備好之後，請使用者按「開始對談」。
import { h, icon } from "../dom.js";

const PAD = 8;          // 打亮的範圍比按鈕大一點
const GAP = 14;         // 說明框和按鈕的距離

/**
 * find：回傳目前的目標元素（每一幀重新找：目標所在的區塊重畫時按鈕會換成新的）。
 * onClose：使用者按了說明框的關閉。回傳 stop()，呼叫就收起提示。
 */
export function coach(find, { title, body, onClose } = {}) {
  const spot = h("div", { class: "coach-spot", "aria-hidden": "true" });
  const pop = h("div", { class: "coach-pop", role: "status" },
    h("div", { class: "coach-h" }, h("b", null, title),
      h("button", { class: "ib sm", type: "button", "aria-label": "關閉提示", onclick: () => { stop(); onClose?.(); } }, icon("x", 16))),
    body ? h("p", null, body) : null,
    h("span", { class: "coach-arrow", "aria-hidden": "true" }));
  const root = h("div", { class: "coach" }, spot, pop);
  document.body.append(root);
  let raf = 0, target = null, stopped = false;

  function frame() {
    if (stopped) return;
    raf = requestAnimationFrame(frame);
    const el = find();
    if (el !== target) { target?.classList.remove("coach-target"); target = el; target?.classList.add("coach-target"); }
    const r = el?.getBoundingClientRect();
    // 新手導覽、對話框開著，或目標看不到：先藏起來
    const hide = !r || !r.width || document.querySelector(".tour, #scrim");
    root.hidden = !!hide;
    if (hide) return;
    Object.assign(spot.style, { left: `${r.left - PAD}px`, top: `${r.top - PAD}px`, width: `${r.width + PAD * 2}px`, height: `${r.height + PAD * 2}px` });
    // 說明框放在按鈕上方（操作列在畫面底部）；上面放不下才放下面
    const pw = pop.offsetWidth, ph = pop.offsetHeight;
    const above = r.top - PAD - GAP - ph >= 12;
    const x = Math.min(Math.max(12, r.left + r.width / 2 - pw / 2), innerWidth - pw - 12);
    const y = above ? r.top - PAD - GAP - ph : r.bottom + PAD + GAP;
    Object.assign(pop.style, { left: `${x}px`, top: `${y}px` });
    pop.dataset.at = above ? "above" : "below";
    pop.style.setProperty("--ax", `${r.left + r.width / 2 - x}px`);     // 箭頭對準按鈕中間
  }

  function stop() {
    if (stopped) return;
    stopped = true;
    cancelAnimationFrame(raf);
    target?.classList.remove("coach-target");
    root.remove();
  }

  frame();
  return stop;
}
