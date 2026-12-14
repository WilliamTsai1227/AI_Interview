// 題庫：職缺頁的「題庫」分頁（生成、追問規則、預設追問、排序、編輯、刪除）。沒有指定職缺時 router 會導到「我的職缺」。
import { del, get, patch, post, put } from "../api.js";
import { jobHead } from "../components/jobhead.js";
import { openSettings } from "../components/settings.js";
import { dots, h, icon, onEnter, replace, skel, trackComposition } from "../dom.js";
import { CATS, DIFF, fuLabel, loadTargets, pickTarget } from "../store.js";
import { setLeaveGuard } from "../router.js";
import { confirmBox, errorToast, openMenu, setHead, toast } from "../ui.js";

export async function render(view, tid, ctx) {
  return bank(view, tid, ctx);
}

async function bank(view, tid, ctx) {
  pickTarget(tid);
  setHead("target", "我的職缺");
  const wrap = h("div", { class: "wrap doc" }, h("div", { class: "center-load" }, dots()));
  view.append(wrap);
  const g = { cats: new Set(), diff: "medium", n: 5, gen: null };
  let target, data, bankN = 0, editing = null, adding = false, poll = null;
  // 正在編輯或新增題目、而且有打字：離開前先確認
  setLeaveGuard(() => [...wrap.querySelectorAll(".qrow textarea")].some((ta) => ta.value.trim() && ta.value.trim() !== (ta.dataset.orig || "")));

  async function load() {
    [target, data, bankN] = await Promise.all([get(`/targets/${tid}`), get(`/targets/${tid}/questions`),
      get("/me/questions").then((r) => r.items.length, () => 0)]);
  }
  try { await load(); } catch (e) {
    if (ctx.isCurrent()) replace(wrap, h("h1", null, "找不到這個職缺"), h("p", null, h("a", { href: "#targets", class: "linkb" }, "回到我的職缺")));
    return;
  }
  if (!ctx.isCurrent()) return;
  setHead("target", target.job.company_name);

  const items = () => data.items;
  const note = trackComposition(h("textarea", { id: "gNote", rows: 1, placeholder: "想加強什麼？例如：多問一些帶人和 Code Review 的問題", "aria-label": "生成需求",
    onkeydown: onEnter(() => generate()) }));

  async function generate() {
    if (g.gen) return;
    try {
      const r = await post(`/targets/${tid}/questions/generate`, { note: note.value.trim(), categories: [...g.cats], difficulty: g.diff, count: g.n });
      g.gen = r.id;
      note.value = "";
      draw();
      watchGeneration();
    } catch (e) { errorToast(e); }
  }

  function watchGeneration() {
    clearTimeout(poll);
    poll = setTimeout(async () => {
      if (!ctx.isCurrent()) return;
      try {
        if (g.gen) {
          const r = await get(`/question-generations/${g.gen}`);
          if (r.status === "succeeded" || r.status === "failed") {
            g.gen = null;
            await load();
            if (r.status === "failed") toast("Ava 這次沒有出題成功，請再試一次");
            else toast(r.created_item_count ? `新增了 ${r.created_item_count} 題到題庫${r.skipped_duplicates ? `，有 ${r.skipped_duplicates} 題和現有題目重複，已略過` : ""}` : "題庫裡已經有這些題目了");
            draw();
            return;
          }
        } else if (data.status === "preparing" || data.pending_generation) {
          await load();
          draw();
          if (data.status === "ready" && !data.pending_generation) { loadTargets(); return; }
        } else return;
      } catch { /* ignore */ }
      watchGeneration();
    }, 1500);
  }

  async function act(fn, ok) {
    try { await fn(); await load(); if (ok) toast(ok); draw(); } catch (e) { errorToast(e); }
  }

  const saveOrder = (ids, focusId) => act(() => put(`/targets/${tid}/questions/order`, { item_ids: ids }))
    .then(() => wrap.querySelector(`.qrow[data-qid="${focusId}"] .qgrip`)?.focus());
  // 鍵盤：在把手上按 ↑／↓ 移動一格
  const move = (i, d) => {
    const ids = items().map((q) => q.id);
    if (!ids[i + d]) return;
    [ids[i], ids[i + d]] = [ids[i + d], ids[i]];
    saveOrder(ids, ids[i + d]);
  };

  // 拖曳排序：按住題目左邊的把手上下拖（滑鼠、觸控都可以），放開後儲存新順序
  function startDrag(e, q) {
    if (e.button > 0 || editing) return;
    e.preventDefault();
    const el = e.currentTarget.closest(".qrow");
    const list = el.parentElement;
    const before = items().map((x) => x.id);
    el.classList.add("dragging");
    document.body.classList.add("qdragging");
        const rows = () => [...list.querySelectorAll(".qrow[data-qid]")];
    const renumber = () => rows().forEach((r, k) => { r.querySelector(".no").textContent = k + 1; });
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
      if (ids.join() !== before.join()) saveOrder(ids, q.id).then(() => toast("已更新順序"));
    };
    addEventListener("pointermove", onMove);
    addEventListener("pointerup", onUp);
    addEventListener("pointercancel", onUp);
  }

  function followupMenu(anchor, q) {
    const f = q.followup;
    openMenu(anchor, [
      { title: "這題要怎麼追問？" },
      { label: "不追問", v: "none", checked: f.mode === "none" },
      ...[1, 2, 3].map((n) => ({ label: `固定追問 ${n} 次`, sub: n === 2 ? "例如主題目加 2 個追問，共三輪" : "次數固定，內容由 Ava 依你的回答寫", v: `fixed${n}`, checked: f.mode === "fixed" && f.count === n })),
      { label: "由 Ava 判斷（最多 1 次）", sub: "回答不夠完整時才追問", v: "adaptive1", checked: f.mode === "adaptive" && f.count === 1 },
      { label: "由 Ava 判斷（最多 2 次）", v: "adaptive2", checked: f.mode === "adaptive" && f.count === 2 },
      { label: "預設追問（自己寫）", sub: "照你寫的追問依序問", v: "planned", checked: f.mode === "planned" },
    ], (v) => {
      const body = v === "none" ? { mode: "none" } : v.startsWith("fixed") ? { mode: "fixed", count: +v.slice(5) }
        : v.startsWith("adaptive") ? { mode: "adaptive", count: +v.slice(8) } : { mode: "planned" };
      act(async () => {
        const r = await put(`/targets/${tid}/questions/${q.id}/followups`, body);
        toast(r.followup.mode === "planned" && !r.followup.planned.length ? "已切換為預設追問，在下面輸入追問後按 Enter" : `已設定：${fuLabel(r.followup)}`);
      }).then(() => { if (v === "planned") wrap.querySelector(`[data-fuin="${q.id}"]`)?.focus(); });
    });
  }

  const savePlanned = (q, list) => act(() => put(`/targets/${tid}/questions/${q.id}/followups`, { mode: "planned", planned: list }));

  function row(q, i) {
    if (editing === q.id) {
      const ta = h("textarea", { rows: 3, "aria-label": "題目內容", value: q.text, dataset: { orig: q.text } });
      setTimeout(() => ta.focus());
      return h("div", { class: "qrow" }, h("span", { class: "qgrip-sp" }), h("span", { class: "no" }, i + 1), h("div", { class: "bd" }, ta,
        h("div", { class: "row", style: "margin-top:8px" },
          h("button", { class: "btn pri sm", type: "button", onclick: () => {
            const v = ta.value.trim();
            if (!v) { toast("題目內容不能是空的"); return; }
            editing = null;
            act(() => patch(`/targets/${tid}/questions/${q.id}`, { text: v }), "已儲存");
          } }, "儲存"),
          h("button", { class: "btn ghost sm", type: "button", onclick: () => { editing = null; draw(); } }, "取消"))));
    }
    const f = q.followup;
    const planned = f.mode === "planned" ? h("div", { class: "fu-list" },
      f.planned.map((p, k) => h("div", { class: "fu-item" }, h("span", { class: "k" }, `追問 ${k + 1}`), h("span", { class: "t" }, p.text),
        h("button", { class: "ib sm", type: "button", "aria-label": "刪除這個追問",
          onclick: () => savePlanned(q, f.planned.filter((_, j) => j !== k).map((x) => x.text)) }, icon("x")))),
      f.planned.length < 5 ? trackComposition(h("input", { class: "inp", dataset: { fuin: q.id }, placeholder: "新增一個預設追問，按 Enter", "aria-label": "新增預設追問", maxlength: 200,
        onkeydown: onEnter((e) => {
          const v = e.target.value.trim();
          if (!v) return;
          savePlanned(q, [...f.planned.map((x) => x.text), v]).then(() => wrap.querySelector(`[data-fuin="${q.id}"]`)?.focus());
        }, { allowShift: false }) })) : null) : null;
    return h("div", { class: "qrow", dataset: { qid: q.id } },
      editing ? h("span", { class: "qgrip-sp" }) : h("button", { class: "qgrip", type: "button", "aria-label": `第 ${i + 1} 題，拖曳或按上下鍵調整順序`, title: "拖曳調整順序",
        onpointerdown: (e) => startDrag(e, q),
        onkeydown: (e) => { if (e.key === "ArrowUp" || e.key === "ArrowDown") { e.preventDefault(); move(i, e.key === "ArrowUp" ? -1 : 1); } } }, icon("grip", 16)),
      h("span", { class: "no" }, i + 1),
      h("div", { class: "bd" }, h("div", { class: "qt" }, q.text),
        h("div", { class: "meta" }, `${q.category}・${DIFF[q.difficulty]}`,
          h("button", { class: "fu-pill", type: "button", onclick: (e) => followupMenu(e.currentTarget, q) }, icon("chat"), `追問：${fuLabel(f)}`, icon("chev"))),
        planned),
      h("div", { class: "ops" },
        h("button", { class: "ib sm", type: "button", "aria-label": "編輯", onclick: () => { editing = q.id; draw(); } }, icon("pencil")),
        h("button", { class: "ib sm", type: "button", "aria-label": "刪除", onclick: async () => {
          const ok = await confirmBox({ title: "刪除這一題？", text: `「${q.text.slice(0, 40)}${q.text.length > 40 ? "⋯" : ""}」和它的預設追問都會從題庫刪除，無法復原。過去的面試報告不受影響。`,
            ok: "刪除", danger: true });
          if (ok) act(() => del(`/targets/${tid}/questions/${q.id}`), "已刪除");
        } }, icon("trash"))));
  }

  function addRow() {
    if (!adding) return h("button", { class: "addrow", type: "button", onclick: () => { adding = true; draw(); } }, icon("plus"), "新增題目");
    const ta = h("textarea", { rows: 4, "aria-label": "題目內容",
      placeholder: "輸入題目，例如：你會怎麼幫助一位剛加入的初階工程師快速上手？\n已經準備好一串題目？直接貼上，每行一題（最多 20 題），題號和項目符號會自動拿掉。" });
    let cat = "自訂";
    const catBtn = h("button", { class: "pill", type: "button", onclick: (e) => openMenu(e.currentTarget, [{ title: "類型" }, ...["自訂", ...CATS].map((c) => ({ label: c, v: c, checked: c === cat }))],
      (v) => { cat = v; catBtn.firstChild.textContent = v; }) }, h("span", { class: "lbl" }, cat), icon("chev"));
    setTimeout(() => { ta.focus(); ta.scrollIntoView({ block: "center" }); });
    return h("div", { class: "qrow" }, h("span", { class: "qgrip-sp" }), h("span", { class: "no" }, items().length + 1), h("div", { class: "bd" }, ta,
      h("div", { class: "row", style: "margin-top:8px" },
        h("button", { class: "btn pri sm", type: "button", onclick: () => {
          const v = ta.value.trim();
          if (!v) { toast("題目內容不能是空的"); return; }
          const lines = v.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
          adding = false;
          if (lines.length === 1) {
            act(() => post(`/targets/${tid}/questions`, { text: v, category: cat }), "已新增，排在 Ava 的題目前面");
            return;
          }
          // 一次貼上多題：自己的題目會排在 Ava 出的題目前面，面試時先問
          let r = null;
          act(async () => { r = await post(`/targets/${tid}/questions/bulk`, { texts: lines, category: cat }); }).then(() => {
            if (r) toast(`已新增 ${r.added} 題${r.skipped ? `（${r.skipped} 題重複，已略過）` : ""}，排在 Ava 的題目前面`);
          });
        } }, "儲存"), catBtn,
        h("button", { class: "btn ghost sm", type: "button", onclick: () => { adding = false; draw(); } }, "取消"))));
  }

  // 預設題庫：每個職缺都想練的題目，一鍵加進這個職缺（已經有的跳過）
  function bankRow() {
    if (adding) return null;
    if (!bankN) return h("p", { class: "faint bq-cta" }, "每個職缺都要練的題目（例如自我介紹）？",
      h("button", { class: "linkb", type: "button", onclick: () => openSettings("bank") }, "放進預設題庫"), "，之後一鍵就能加到每個職缺。");
    return h("p", { class: "faint bq-cta" },
      h("button", { class: "linkb", type: "button", onclick: () => {
        let r = null;
        act(async () => { r = await post("/me/questions/apply", { target_ids: [tid] }); })
          .then(() => { if (r) toast(r.added ? `已從預設題庫加入 ${r.added} 題，排在 Ava 的題目前面` : "預設題庫的題目都已經在這裡了"); });
      } }, icon("plus"), `加入預設題庫的題目（${bankN} 題）`),
      h("span", null, "・"), h("button", { class: "linkb", type: "button", onclick: () => openSettings("bank") }, "編輯預設題庫"));
  }

  function draw() {
    if (!ctx.isCurrent()) return;
    const catLbl = g.cats.size ? [...g.cats].slice(0, 2).join("、") + (g.cats.size > 2 ? ` +${g.cats.size - 2}` : "") : "題目類型";
    const catMenu = (anchor) => openMenu(anchor, [{ title: "題目類型（可複選）" }, ...CATS.map((c) => ({ label: c, v: c, checked: g.cats.has(c) }))],
      (v) => { g.cats.has(v) ? g.cats.delete(v) : g.cats.add(v); draw(); catMenu(wrap.querySelector("#gCat")); });
    const preparing = data.status === "preparing";
    const loading = g.gen || data.pending_generation;
    replace(wrap,
      jobHead({ ...target, question_set: { ...target.question_set, item_count: items().length } }, "questions"),
      h("p", { class: "muted" }, "練習這個職缺時，Ava 會照這個順序提問。想加強什麼就告訴她，她會依你的履歷和這個職缺再出幾題。",
        items().length > 1 ? h("span", { class: "qtip" }, icon("grip", 14), "按住題目左邊的把手上下拖曳，就能調整順序") : null),
      h("div", { class: "composer", style: "margin-top:16px" }, note,
        h("div", { class: "c-bar" },
          h("button", { class: "pill", type: "button", id: "gCat", onclick: (e) => catMenu(e.currentTarget) }, icon("sliders"), h("span", { class: "lbl" }, catLbl), icon("chev")),
          h("button", { class: "pill", type: "button", onclick: (e) => openMenu(e.currentTarget, [{ title: "難度" }, ...Object.entries(DIFF).map(([k, l]) => ({ label: l, v: k, checked: g.diff === k }))], (v) => { g.diff = v; draw(); }) },
            h("span", { class: "lbl" }, DIFF[g.diff]), icon("chev")),
          h("button", { class: "pill", type: "button", onclick: (e) => openMenu(e.currentTarget, [{ title: "題數" }, ...[3, 5, 8, 10].map((n) => ({ label: `${n} 題`, v: n, checked: g.n === n }))], (v) => { g.n = v; draw(); }) },
            h("span", { class: "lbl" }, `${g.n} 題`), icon("chev")),
          h("span", { class: "sp" }),
          h("button", { class: "send", type: "button", "aria-label": "生成題目", disabled: !!loading || preparing, onclick: generate }, icon("up")))),
      h("div", { style: "margin-top:22px" },
        preparing ? [skel(2), h("p", { class: "faint", style: "padding:6px 10px" }, "Ava 正在依職缺出第一組題目⋯")] : null,
        !items().length && !loading && !preparing ? h("p", { class: "muted", style: "padding:14px 10px" }, "這個職缺還沒有題目。在上面輸入你想加強的方向，按 ↑ 讓 Ava 生成。") : null,
        items().map(row),
        loading && !preparing ? skel(2) : null,
        addRow(), bankRow()));
  }

  draw();
  if (data.status === "preparing" || data.pending_generation) watchGeneration();
  return () => clearTimeout(poll);
}
