// 拖曳排序：按住一列的把手上下拖（滑鼠、觸控都可以），放開後回傳新的順序。職缺題庫、常用題目共用。
// 每一列要有 data-qid，列裡的 .no 是題號（拖曳中會跟著重新編號）。

/** 在把手的 pointerdown 呼叫。onDrop(ids)：順序有變才會呼叫，ids 是新順序的 data-qid。 */
export function startDragSort(e, onDrop) {
  if (e.button > 0) return;
  e.preventDefault();
  const el = e.currentTarget.closest("[data-qid]");
  const list = el.parentElement;
  const rows = () => [...list.children].filter((r) => r.dataset.qid);
  const before = rows().map((r) => r.dataset.qid);
  el.classList.add("dragging");
  document.body.classList.add("qdragging");
  const renumber = () => rows().forEach((r, k) => { const no = r.querySelector(".no"); if (no) no.textContent = k + 1; });
  const onMove = (ev) => {
    if (ev.pointerId !== e.pointerId) return;
    // 靠近視窗上下緣時自動捲動
    if (ev.clientY < 70) scrollBy(0, -12); else if (ev.clientY > innerHeight - 70) scrollBy(0, 12);
    const others = rows().filter((r) => r !== el);
    const next = others.find((r) => { const b = r.getBoundingClientRect(); return ev.clientY < b.top + b.height / 2; });
    const last = others[others.length - 1];
    if (next && el.nextElementSibling !== next) { list.insertBefore(el, next); renumber(); }
    else if (!next && last && last.nextElementSibling !== el) { last.after(el); renumber(); }
  };
  // 監聽 window 而不是把手：拖曳中這一列會在 DOM 裡移動位置，瀏覽器會因此取消把手的 pointer capture
  const onUp = (ev) => {
    if (ev.pointerId !== e.pointerId) return;
    removeEventListener("pointermove", onMove);
    removeEventListener("pointerup", onUp);
    removeEventListener("pointercancel", onUp);
    el.classList.remove("dragging");
    document.body.classList.remove("qdragging");
    const ids = rows().map((r) => r.dataset.qid);
    if (ids.join() !== before.join()) onDrop(ids);
  };
  addEventListener("pointermove", onMove);
  addEventListener("pointerup", onUp);
  addEventListener("pointercancel", onUp);
}
