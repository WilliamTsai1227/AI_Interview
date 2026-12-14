// 常用題目（#bank）：每個職缺都會被問的題目，例如自我介紹、離職原因。一題一題加入、拖曳排序；
// 可以加到全部職缺、新增職缺時自動加入，開始面試時也能選「常用題目」只練這些題。
import { del, get, patch, post, put } from "../api.js";
import { startDragSort } from "../components/dragsort.js";
import { dots, h, icon, onEnter, replace, trackComposition } from "../dom.js";
import { setLeaveGuard } from "../router.js";
import { S } from "../store.js";
import { confirmBox, errorToast, setHead, toast } from "../ui.js";

export async function render(view, _arg, ctx) {
  setHead("book", "常用題目");
  const wrap = h("div", { class: "wrap doc" }, h("h1", null, "常用題目"), h("div", { class: "center-load" }, dots()));
  view.append(wrap);
  let data;
  try { data = await get("/me/questions"); } catch (e) { if (ctx.isCurrent()) { errorToast(e); replace(wrap, h("h1", null, "常用題目")); } return; }
  if (!ctx.isCurrent()) return;
  let editing = null, busy = false;
  // 正在編輯、而且改了內容：離開前先確認
  setLeaveGuard(() => [...wrap.querySelectorAll(".qrow textarea")].some((ta) => ta.value.trim() !== (ta.dataset.orig || "")));

  async function act(fn, ok) {
    if (busy) return;
    busy = true;
    try {
      const r = await fn();
      data = await get("/me/questions");
      const msg = typeof ok === "function" ? ok(r) : ok;
      if (msg) toast(msg);
    } catch (e) { errorToast(e); }
    busy = false;
    draw();
  }

  // 一次輸入一題，按 Enter 加入；輸入框留著焦點，可以接著打下一題。貼上多行文字時一次加入多題
  const inp = trackComposition(h("input", { class: "inp", maxlength: 500, enterkeyhint: "done", "aria-label": "新增一題常用題目",
    placeholder: "輸入一題，按 Enter 加入" }));
  const save = (lines, keep = "") => act(() => post("/me/questions", { texts: lines }), (r) => {
    inp.value = keep;
    if (lines.length === 1) return r.added ? null : "這題已經在常用題目裡了";
    return `已新增 ${r.added} 題${r.skipped ? `（${r.skipped} 題重複，已略過）` : ""}`;
  }).then(() => inp.focus());
  const add = () => {
    const v = inp.value.trim();
    if (!v) { inp.focus(); return; }
    save([v]);
  };
  inp.addEventListener("keydown", onEnter(add, { allowShift: false }));
  inp.addEventListener("paste", (e) => {
    const lines = (e.clipboardData?.getData("text") || "").split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
    if (lines.length < 2) return;       // 一行的照一般貼上
    e.preventDefault();
    save(lines, inp.value);
  });

  const saveOrder = (ids, focusId) => act(() => put("/me/questions/order", { item_ids: ids }))
    .then(() => wrap.querySelector(`.qrow[data-qid="${focusId}"] .qgrip`)?.focus());
  const move = (i, d) => {       // 鍵盤：在把手上按 ↑／↓ 移動一格
    const ids = data.items.map((q) => q.id);
    if (!ids[i + d]) return;
    [ids[i], ids[i + d]] = [ids[i + d], ids[i]];
    saveOrder(ids, ids[i + d]);
  };

  function row(q, i) {
    if (editing === q.id) {
      const ta = trackComposition(h("textarea", { rows: 2, "aria-label": "題目內容", value: q.text, dataset: { orig: q.text } }));
      const ok = () => {
        const v = ta.value.trim();
        if (!v) { toast("題目內容不能是空的"); return; }
        editing = null;
        act(() => patch(`/me/questions/${q.id}`, { text: v }), "已儲存");
      };
      ta.addEventListener("keydown", onEnter(ok));
      setTimeout(() => ta.focus());
      return h("div", { class: "qrow" }, h("span", { class: "qgrip-sp" }), h("span", { class: "no" }, i + 1), h("div", { class: "bd" }, ta,
        h("div", { class: "row", style: "margin-top:8px" },
          h("button", { class: "btn pri sm", type: "button", onclick: ok }, "儲存"),
          h("button", { class: "btn ghost sm", type: "button", onclick: () => { editing = null; draw(); } }, "取消"))));
    }
    return h("div", { class: "qrow", dataset: { qid: q.id } },
      editing ? h("span", { class: "qgrip-sp" }) : h("button", { class: "qgrip", type: "button", "aria-label": `第 ${i + 1} 題，拖曳或按上下鍵調整順序`, title: "拖曳調整順序",
        onpointerdown: (e) => startDragSort(e, (ids) => saveOrder(ids, q.id).then(() => toast("已更新順序"))),
        onkeydown: (e) => { if (e.key === "ArrowUp" || e.key === "ArrowDown") { e.preventDefault(); move(i, e.key === "ArrowUp" ? -1 : 1); } } }, icon("grip", 16)),
      h("span", { class: "no" }, i + 1),
      h("div", { class: "bd" }, h("div", { class: "qt" }, q.text)),
      h("div", { class: "ops" },
        h("button", { class: "ib sm", type: "button", "aria-label": "編輯", onclick: () => { editing = q.id; draw(); } }, icon("pencil")),
        h("button", { class: "ib sm", type: "button", "aria-label": "刪除", onclick: async () => {
          if (await confirmBox({ title: "刪除這一題？", text: "只會從常用題目刪除；已經加到職缺題庫裡的這一題會留著。", ok: "刪除", danger: true })) {
            act(() => del(`/me/questions/${q.id}`), "已刪除");
          }
        } }, icon("trash"))));
  }

  async function applyAll() {
    const n = (S.targets || []).length;
    if (!n) { toast("還沒有職缺；可以先打開「新增職缺時自動加入」"); return; }
    if (!(await confirmBox({ title: `加到全部 ${n} 個職缺？`, text: "每個職缺的題庫都會加入這些題目，排在 Ava 出的題目前面；已經有的題目會跳過。", ok: "加入" }))) return;
    act(() => post("/me/questions/apply", {}), (r) => r.added ? `已把 ${r.added} 題加到 ${r.targets} 個職缺` : "每個職缺都已經有這些題目了");
  }

  function draw() {
    if (!ctx.isCurrent()) return;
    const items = data.items;
    replace(wrap,
      h("h1", null, "常用題目"),
      h("p", { class: "muted" }, "每個職缺都會被問的題目放這裡，例如自我介紹、離職原因。加到職缺就不用每個職缺重複輸入；開始面試時選「常用題目」，也能只練這些題。",
        items.length > 1 ? h("span", { class: "qtip" }, icon("grip", 14), "按住題目左邊的把手上下拖曳，就能調整順序") : null),
      h("div", { style: "margin-top:18px" },
        items.length ? items.map(row) : h("p", { class: "muted", style: "padding:14px 10px" }, "還沒有題目。在下面一題一題加入你常被問到的題目。")),
      h("div", { class: "bq-add" }, inp, h("button", { class: "btn pri", type: "button", onclick: add }, icon("plus"), "加入")),
      h("p", { class: "faint", style: "margin:6px 0 0;font-size:.84rem" }, "已經準備好一串題目？直接貼上，每行會變成一題（一次最多 20 題）"),
      h("h2", null, "加到職缺"),
      h("label", { class: "srow", style: "cursor:pointer" },
        h("span", null, "新增職缺時自動加入", h("span", { class: "faint", style: "display:block;font-size:.84rem" }, "之後新增的職缺，題庫裡會先放好這些題目")),
        h("input", { type: "checkbox", checked: data.auto_apply, "aria-label": "新增職缺時自動加入常用題目",
          onchange: (e) => act(() => put("/me/questions/auto-apply", { on: e.target.checked }), e.target.checked ? "之後新增的職缺會自動加入常用題目" : "已關閉自動加入") })),
      h("div", { class: "srow" },
        h("span", null, "加到現有的職缺", h("span", { class: "faint", style: "display:block;font-size:.84rem" }, "也可以在職缺的「題庫」分頁，只加到那一個職缺")),
        h("button", { class: "btn out sm", type: "button", disabled: !items.length, onclick: applyAll }, "加到全部職缺")));
  }
  draw();
}
