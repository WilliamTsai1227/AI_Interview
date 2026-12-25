// 拖曳排序：按住一列的把手上下拖（滑鼠、觸控都可以），放開後回傳新的順序。職缺題庫、常用題目共用。
// 每一列要有 data-qid，列裡的 .no 是題號（拖曳中會跟著重新編號）。
// 拖曳中整列浮起來（陰影、略放大）跟著手指走；其他列滑開讓位；放開後滑回定位。

const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/** 在把手的 pointerdown 呼叫。onDrop(ids)：順序有變才會呼叫，ids 是新順序的 data-qid。 */
export function startDragSort(e, onDrop) {
  if (e.button > 0) return;
  e.preventDefault();
  const el = e.currentTarget.closest("[data-qid]");
  const list = el.parentElement;
  const rows = () => [...list.children].filter((r) => r.dataset.qid);
  const before = rows().map((r) => r.dataset.qid);
  const animate = !reduced();
  // 抓住的位置離這一列頂端多遠：拖曳中這一列的頂端 = 指標位置 − grab
  const grab = e.clientY - el.getBoundingClientRect().top;
  let lastY = e.clientY;

  el.classList.add("dragging");
  document.body.classList.add("qdragging");
  const renumber = () => rows().forEach((r, k) => { const no = r.querySelector(".no"); if (no) no.textContent = k + 1; });

  // 各列在 list 裡「本來該在」的位置（不含拖曳、滑動的位移）：offsetTop 不受 transform 影響。
  // list 自己是 offsetParent 時 offsetTop 已經是相對 list；不是的話要扣掉 list 的 offsetTop
  const rel = (r) => r.offsetTop - (r.offsetParent === list ? 0 : list.offsetTop);
  const naturalTop = () => list.getBoundingClientRect().top + rel(el);
  const follow = () => { el.style.transform = `translateY(${lastY - grab - naturalTop()}px) scale(1.015)`; };

  // 其他列換位置時用 FLIP 滑過去，不要瞬間跳位
  function reorder(move) {
    const others = rows().filter((r) => r !== el);
    const was = animate ? new Map(others.map((r) => [r, r.getBoundingClientRect().top])) : null;
    move();
    renumber();
    follow();
    if (!animate) return;
    for (const r of others) {
      const d = was.get(r) - r.getBoundingClientRect().top;
      if (!d) continue;
      r.style.transition = "none";
      r.style.transform = `translateY(${d}px)`;
      r.getBoundingClientRect();       // 先套用起點，下一步才有轉場
      r.style.transition = "transform .18s ease";
      r.style.transform = "";
    }
  }

  const place = () => {
    follow();
    // 用這一列現在的中線，跟其他列「本來的」中線比（其他列可能還在滑動，不能用畫面上的位置）
    const mid = lastY - grab - list.getBoundingClientRect().top + el.offsetHeight / 2;
    const others = rows().filter((r) => r !== el);
    const next = others.find((r) => mid < rel(r) + r.offsetHeight / 2);
    const last = others[others.length - 1];
    if (next && el.nextElementSibling !== next) reorder(() => list.insertBefore(el, next));
    else if (!next && last && last.nextElementSibling !== el) reorder(() => last.after(el));
  };

  const onMove = (ev) => {
    if (ev.pointerId !== e.pointerId) return;
    lastY = ev.clientY;
    // 靠近視窗上下緣時自動捲動（捲動後由 onScroll 更新位置）
    if (ev.clientY < 70) scrollBy(0, -12); else if (ev.clientY > innerHeight - 70) scrollBy(0, 12);
    place();
  };
  const onScroll = () => place();

  // 監聽 window 而不是把手：拖曳中這一列會在 DOM 裡移動位置，瀏覽器會因此取消把手的 pointer capture
  const onUp = (ev) => {
    if (ev.pointerId !== e.pointerId) return;
    removeEventListener("pointermove", onMove);
    removeEventListener("pointerup", onUp);
    removeEventListener("pointercancel", onUp);
    removeEventListener("scroll", onScroll, true);
    document.body.classList.remove("qdragging");
    const done = () => {
      el.classList.remove("dragging", "settling");
      for (const r of rows()) r.style.transition = r.style.transform = "";
    };
    if (animate) {
      // 放開：從手指的位置滑回空出來的格子，再放下
      el.classList.add("settling");
      el.style.transition = "transform .16s ease";
      el.style.transform = "";
      setTimeout(done, 170);
    } else done();
    const ids = rows().map((r) => r.dataset.qid);
    if (ids.join() !== before.join()) onDrop(ids);
  };
  addEventListener("pointermove", onMove);
  addEventListener("pointerup", onUp);
  addEventListener("pointercancel", onUp);
  addEventListener("scroll", onScroll, true);
  follow();
}
