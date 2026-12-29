// 新增職缺：貼網址自動讀出內容（讀不到再貼內文），加入後 AI 自動出第一組題目並產生面試建議。
import { post } from "../api.js";
import { h, icon } from "../dom.js";
import { rerender } from "../router.js";
import { mobile, renderSide } from "../shell.js";
import { feature, loadMe, loadTargets, pickTarget } from "../store.js";
import { costTag, insufficientDialog, rememberReturn } from "./wallet.js";
import { closeModal, openModal, toast } from "../ui.js";
import { isGuest, openLogin, savePendingJd } from "../guest.js";
import { openImportGuide } from "./importer.js";

const JD_LOGIN = "登入後就能貼上職缺，AI 會依職缺和你的履歷出題。";

// text、url：預先填好的內容（從產品介紹頁貼過來的、訪客登入前貼好的）；submit：打開後直接送出（登入完回來）
// 訪客一按就跳登入框，不先打開表單，免得誤會不用登入就能用；帶了內容（從產品介紹頁貼的）先記下來，登入後自動加入
// title0、company0：一鍵匯入讀到的名稱
export function openJd({ after, text, url: link0, title: title0, company: company0, submit = false } = {}) {
  if (isGuest()) {
    if (text?.trim()) savePendingJd(text.trim(), (link0 || "").trim());
    openLogin({ reason: text?.trim() ? "登入後就會把這個職缺加入「我的職缺」，AI 會馬上開始出題。" : JD_LOGIN });
    return;
  }
  // 職缺名稱、公司名稱選填（沒填 AI 會從內容整理）；有填就照填的，AI 不會改
  const title = h("input", { class: "inp", maxlength: 120, autocomplete: "off", placeholder: "例如：Senior Frontend Engineer", value: title0 || undefined });
  const company = h("input", { class: "inp", maxlength: 120, autocomplete: "off", placeholder: "例如：Acme Inc.", value: company0 || undefined });
  const ta = h("textarea", { class: "inp", rows: 8, style: "min-height:170px", value: text || undefined,
    placeholder: "用網址讀取後會自動填好；讀不到的話，把職缺頁的工作內容、條件要求整段貼上" });
  const url = h("input", { class: "inp", type: "url", maxlength: 1000, "aria-label": "職缺網址", autocomplete: "off",
    placeholder: "https://…（公司官網、Greenhouse、Lever 的職缺頁）", value: link0 || undefined });
  const err = h("div", { class: "form-err", role: "alert", style: "margin-top:8px" });
  const hint = "貼上網址會自動讀出職缺內容。104、CakeResume、LinkedIn 和不少大公司官網不開放自動讀取，請用上面的「一鍵匯入」或把內容貼到下面。";
  const note = h("div", { class: "faint", role: "status", style: "font-size:.8rem;margin-top:6px" }, hint);
  // 一鍵匯入（書籤小工具）：在職缺頁按一下就加入，伺服器讀不到的網站也可以；手機不支援
  // 放在最上面、紅底：比貼網址更好用（每個網站都能用），要讓人一眼看到
  const guide = mobile() ? null : h("button", { class: "jd-import", type: "button", onclick: () => openImportGuide() },
    h("span", { class: "jd-import-t" }, h("b", null, "用書籤一鍵匯入職缺"),
      h("small", null, "104、Cake、公司官網都能用：在職缺頁按一下書籤就加入，不用複製貼上")),
    h("span", { class: "jd-import-go" }, "安裝書籤", icon("right", 14)));

  // 貼網址 → 讀出內容填進下面的欄位（不建立職缺、不扣點），使用者確認後再按「加入我的職缺」
  let reading = null, readFor = "", auto = { raw: "", title: "", company: "" };   // auto：上次讀取自動填入的內容
  // 換網址重讀時，清掉上一次自動填的（使用者自己改過的留著）
  const clearAuto = () => {
    if (auto.raw && ta.value === auto.raw) ta.value = "";
    if (auto.title && title.value === auto.title) title.value = "";
    if (auto.company && company.value === auto.company) company.value = "";
    auto = { raw: "", title: "", company: "" };
  };
  const read = async () => {
    const link = url.value.trim();
    if (!link || link === readFor || reading) return;
    readFor = link;
    err.textContent = "";
    clearAuto();
    note.className = "faint"; note.textContent = "正在讀取職缺內容⋯";
    fetchBtn.disabled = true;
    reading = post("/targets/import-url", { url: link });
    try {
      const r = await reading;
      if (!url.isConnected) return;
      url.value = r.source_url;
      readFor = r.source_url;
      if (!ta.value.trim()) { ta.value = r.raw_text; auto.raw = r.raw_text; }
      if (r.title && !title.value.trim()) { title.value = r.title; auto.title = r.title; }
      if (r.company_name && !company.value.trim()) { company.value = r.company_name; auto.company = r.company_name; }
      note.className = "jd-ok"; note.textContent = "已讀出職缺內容，確認沒問題就按「加入我的職缺」，有需要也可以先修改。";
    } catch (e) {
      if (!url.isConnected) return;
      readFor = "";
      note.className = "form-err"; note.textContent = e.message || "讀取失敗，請把職缺內容貼到下面";
      const why = e.details?.reason;
      if (["unsupported_site", "blocked", "login", "no_content"].includes(why)) guide?.classList.add("hot");
      if (why !== "search_page" && why !== "invalid_url") ta.focus();
    } finally {
      reading = null;
      fetchBtn.disabled = false;
    }
  };
  const fetchBtn = h("button", { class: "btn out", type: "button", onclick: read }, "讀取");
  url.addEventListener("paste", () => setTimeout(read, 0));
  url.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); read(); } });
  // 把網址貼進內容框：搬到網址欄並自動讀取
  ta.addEventListener("paste", () => setTimeout(() => {
    const v = ta.value.trim();
    if (/^https?:\/\/\S+$/i.test(v) && !url.value.trim()) { url.value = v; ta.value = ""; read(); }
  }, 0));
  const go = h("button", { class: "btn pri", type: "button", onclick: async () => {
    const t = ta.value.trim();
    if (t.length < 20) { err.textContent = "職缺描述內容太短，至少要有工作內容"; ta.focus(); return; }
    if (/[<>]/.test(title.value + company.value)) { err.textContent = "職缺名稱和公司名稱不能包含 < 或 >"; return; }
    const link = url.value.trim();
    if (link && !/^https?:\/\/\S+$/i.test(link)) { err.textContent = "職缺網址要以 http:// 或 https:// 開頭"; return; }
    if (reading) { err.textContent = "還在讀取職缺內容，請稍等"; return; }
    go.disabled = true;
    go.textContent = "加入中⋯";
    try {
      const target = await post("/targets", { raw_text: t, source_url: link || null,
        title: title.value.trim() || null, company_name: company.value.trim() || null });
      pickTarget(target.id);
      await Promise.all([loadTargets(), loadMe()]);
      closeModal();
      renderSide();
      toast("已加入我的職缺，AI 正在出題");
      if (after) after(target);
      else if (location.hash !== "#new") location.hash = "#new";
      else rerender();
    } catch (e) {
      go.disabled = false;
      go.textContent = "加入我的職缺";
      if (e.code === "INSUFFICIENT_CREDITS") {
        // 先把貼好的內容留著：儲值完回來時會自動打開「新增職缺」並填好（不會自動送出）
        try { sessionStorage.setItem("landing-jd", t); } catch { /* 無痕模式 */ }
        rememberReturn();
        insufficientDialog(e.details);
        return;
      }
      err.textContent = e.message;
    }
  } }, "加入我的職缺");
  openModal({ title: "新增職缺", cls: "sm", body: [
    h("p", { class: "muted" }, "加入「我的職缺」後，AI 會整理工作內容與條件，並自動出第一組題目。"),
    guide,
    h("label", { class: "cfield" }, h("span", { class: "k" }, "職缺網址", h("small", null, "貼上就會自動讀取")),
      h("div", { class: "row", style: "gap:8px;flex-wrap:nowrap" }, url, fetchBtn), note),
    h("div", { class: "jd-names" },
      h("label", { class: "cfield" }, h("span", { class: "k" }, "職缺名稱", h("small", null, "選填")), title),
      h("label", { class: "cfield" }, h("span", { class: "k" }, "公司名稱", h("small", null, "選填")), company)),
    h("label", { class: "cfield" }, h("span", { class: "k" }, "職缺描述內容", h("small", null, "名稱沒填的話，AI 會從這裡整理出來")), ta), err,
    h("div", { class: "row", style: "justify-content:flex-end;align-items:center;margin-top:14px;gap:8px" },
      costTag("target_create", "加入後扣"),
      h("button", { class: "btn ghost", type: "button", onclick: closeModal }, "取消"), go),
  ] });
  if (submit) go.click();
  else if (link0 && !text) read();
  else (text ? title : url).focus();
}

/** 「新增職缺」選單：貼上職缺或到職缺搜尋挑選。 */
export function addTargetMenuItems() {
  return [{ icon: "plus", label: "貼上職缺網址或內容", v: "jd" },
    ...(feature("job_search") ? [{ icon: "search", label: "到職缺搜尋挑選", v: "jobs" }] : [])];
}
/** 「新增職缺」按鈕：訪客直接跳登入框，不先列出選單。 */
export function guestAddTarget() {
  if (!isGuest()) return false;
  openLogin({ reason: JD_LOGIN });
  return true;
}
export function onAddTargetPick(v) {
  if (v === "jobs") location.hash = "#jobs";
  else openJd();
}
