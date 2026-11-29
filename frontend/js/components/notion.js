// 匯出到 Notion：第一次匯出先問使用者「AI Interview」頁面建好了沒（選既有的，或幫他建立），
// 確認要寫什麼之後才呼叫後端。每一類紀錄是那個頁面裡的一個 inline 資料庫（後端 app/modules/notion/databases.py）。
import { get, post } from "../api.js";
import { dots, h, icon, replace } from "../dom.js";
import { closeModal, confirmBox, errorToast, openModal, toast } from "../ui.js";
import { openSettings } from "./settings.js";

const busy = (text) => h("p", { class: "muted", style: "display:flex;align-items:center;gap:10px" }, dots(), text);

/** 選擇或建立放紀錄的頁面 → Promise<page | null>（使用者關掉對話框時是 null）。 */
export function chooseNotionPage({ title = "要把紀錄放在 Notion 的哪裡？" } = {}) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); } };
    const body = h("div");
    const err = h("div", { class: "form-err", role: "alert" });
    const save = async (pageId, btn) => {
      if (btn) btn.disabled = true;
      err.textContent = "";
      replace(body, busy(pageId ? "正在連結這個頁面⋯" : "正在 Notion 建立「AI Interview」頁面⋯"));
      try {
        const st = await post("/notion/setup", pageId ? { page_id: pageId } : {});
        finish(st.page);
        closeModal();
        toast(pageId ? `之後的紀錄會放在「${st.page.title}」` : "已在 Notion 建立「AI Interview」頁面");
      } catch (e) { err.textContent = e.message; ask(); }
    };
    const ask = () => replace(body,
      h("p", { class: "muted" }, "AI Interview 會在 Notion 的一個頁面裡，用資料庫分類存放你的紀錄，例如「面試報告」，每次匯出就是裡面的一筆。"),
      h("p", { style: "margin-top:12px;font-weight:500" }, "你已經在 Notion 建好這個頁面了嗎？"), err,
      h("div", { style: "display:flex;flex-direction:column;gap:8px;margin-top:16px" },
        h("button", { class: "btn pri", type: "button", onclick: (e) => save(null, e.currentTarget) }, icon("plus"), "還沒有，幫我建立「AI Interview」頁面"),
        h("button", { class: "btn out", type: "button", onclick: pick }, icon("search"), "已經建好了，選擇那個頁面")),
      h("p", { class: "faint", style: "margin-top:12px" }, "新建立的頁面只有你看得到，之後可以在 Notion 裡自由搬移。"));
    const pick = () => {
      const list = h("div", { style: "margin-top:12px;min-height:60px" });
      let timer = null;
      const search = async () => {
        replace(list, busy("搜尋中⋯"));
        try {
          const r = await get(`/notion/pages?q=${encodeURIComponent(input.value.trim())}`);
          replace(list, r.items.length ? r.items.map((p) => h("button", { class: "hrow", type: "button", style: "width:100%;text-align:left",
            onclick: (e) => save(p.id, e.currentTarget) },
          h("span", { class: "bd" }, h("b", null, p.title), p.path ? h("span", { class: "m" }, p.path) : null),
          h("span", { class: "ch" }, icon("right"))))
            : h("p", { class: "faint", style: "padding:12px 0" }, "找不到符合的頁面。換個關鍵字，或改成讓我們建立新的。"));
        } catch (e) { replace(list, h("p", { class: "form-err" }, e.message)); }
      };
      const input = h("input", { class: "inp", type: "search", value: "AI Interview", "aria-label": "搜尋 Notion 頁面", autocomplete: "off",
        oninput: () => { clearTimeout(timer); timer = setTimeout(search, 300); } });
      replace(body, h("p", { class: "muted" }, "搜尋你的 Notion 頁面，點一下就會把紀錄放在那裡。頁面裡已經有「面試報告」資料庫的話會直接沿用。"),
        h("div", { style: "margin-top:12px" }, input), err, list,
        h("div", { class: "row", style: "justify-content:space-between;margin-top:14px" },
          h("button", { class: "linkb", type: "button", onclick: ask }, icon("left", 14), "上一步"),
          h("button", { class: "linkb", type: "button", onclick: (e) => save(null, e.currentTarget) }, "改成建立新的頁面")));
      input.focus();
      search();
    };
    openModal({ title, cls: "sm", body: [body], onClose: () => finish(null) });
    ask();
  });
}

/** 先確認連線與頁面，再讓使用者確認要寫入什麼。
 *  key：資料庫代號（interview_reports）；dbTitle：顯示名稱；label：這筆紀錄的名稱；run：真正呼叫匯出 API 的函式。 */
export async function exportToNotion({ key, refId, dbTitle, label, run }) {
  let st;
  try { st = await get("/notion"); } catch (e) { errorToast(e); return; }
  if (!st.enabled) { toast("Notion 匯出尚未開放"); return; }
  if (!st.connected || st.status === "error") {
    const ok = await confirmBox({ title: st.connected ? "Notion 連線已失效" : "先連接 Notion",
      text: st.connected ? "重新連接 Notion 後就能匯出。" : "匯出前要先授權你的 Notion 帳號，授權完回到這裡再按一次匯出。", ok: "前往連接" });
    if (ok) openSettings("mcp");
    return;
  }
  const page = st.page || await chooseNotionPage();
  if (!page) return;
  let rec = { url: null };
  try { rec = await get(`/notion/records/${key}/${refId}`); } catch { /* 當成沒匯出過 */ }
  const ok = await confirmBox({
    title: rec.url ? "更新 Notion 裡的這筆紀錄？" : "匯出到 Notion？",
    text: rec.url ? `會用目前的內容更新「${page.title}」裡「${dbTitle}」的這筆紀錄：${label}。你在 Notion 裡對這頁內文的修改會被覆蓋。`
      : `會在「${page.title}」的「${dbTitle}」資料庫新增一筆：${label}。${page.databases?.some((d) => d.key === key) ? "" : "還沒有這個資料庫的話會先建立。"}`,
    ok: rec.url ? "更新" : "匯出",
  });
  if (!ok) return;
  openModal({ title: "匯出到 Notion", cls: "sm", body: [busy("正在寫入 Notion，通常要幾秒鐘⋯")] });
  try {
    const r = await run();
    openModal({ title: r.updated ? "已更新 Notion" : "已匯出到 Notion", cls: "sm", body: [
      h("p", { class: "muted" }, `放在「${r.page_title}」的「${r.database}」資料庫。`),
      h("div", { class: "row", style: "justify-content:flex-end;margin-top:18px" },
        h("button", { class: "btn out", type: "button", onclick: () => closeModal() }, "關閉"),
        r.url ? h("a", { class: "btn pri", href: r.url, target: "_blank", rel: "noopener", onclick: () => closeModal() }, icon("share"), "在 Notion 打開") : null),
    ] });
  } catch (e) {
    closeModal();
    if (e.code === "NOTION_SETUP_REQUIRED") { toast("找不到原本的 Notion 頁面，請重新選擇"); return exportToNotion({ key, refId, dbTitle, label, run }); }
    if (e.code === "MCP_NOT_CONNECTED") { toast(e.message); openSettings("mcp"); return; }
    errorToast(e);
  }
}
