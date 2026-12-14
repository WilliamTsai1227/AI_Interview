// 貼上新職缺：加入目標職缺後，Ava 自動出第一組題目並產生面試建議。
import { post } from "../api.js";
import { h } from "../dom.js";
import { rerender } from "../router.js";
import { renderSide } from "../shell.js";
import { feature, loadMe, loadTargets, pickTarget } from "../store.js";
import { costTag, insufficientDialog, rememberReturn } from "./wallet.js";
import { closeModal, openModal, toast } from "../ui.js";
import { isGuest, openLogin, savePendingJd } from "../guest.js";

const JD_LOGIN = "登入後就能貼上職缺，Ava 會依職缺和你的履歷出題。";

// text、url：預先填好的內容（從產品介紹頁貼過來的、訪客登入前貼好的）；submit：打開後直接送出（登入完回來）
// 訪客一按就跳登入框，不先打開表單，免得誤會不用登入就能用；帶了內容（從產品介紹頁貼的）先記下來，登入後自動加入
export function openJd({ after, text, url: link0, submit = false } = {}) {
  if (isGuest()) {
    if (text?.trim()) savePendingJd(text.trim(), (link0 || "").trim());
    openLogin({ reason: text?.trim() ? "登入後就會把這個職缺加入「我的職缺」，Ava 會馬上開始出題。" : JD_LOGIN });
    return;
  }
  // 職缺名稱、公司名稱選填（沒填 Ava 會從內容整理）；有填就照填的，Ava 不會改
  const title = h("input", { class: "inp", maxlength: 120, autocomplete: "off", placeholder: "例如：Senior Frontend Engineer" });
  const company = h("input", { class: "inp", maxlength: 120, autocomplete: "off", placeholder: "例如：Acme Inc." });
  const ta = h("textarea", { class: "inp", rows: 8, style: "min-height:170px", value: text || undefined,
    placeholder: "工作內容、條件要求、加分條件⋯⋯從職缺頁面整段複製貼上就好" });
  const url = h("input", { class: "inp", type: "url", maxlength: 1000, "aria-label": "職缺網址",
    placeholder: "https://www.104.com.tw/job/…", value: link0 || undefined });
  const err = h("div", { class: "form-err", role: "alert", style: "margin-top:8px" });
  const go = h("button", { class: "btn pri", type: "button", onclick: async () => {
    const t = ta.value.trim();
    if (t.length < 20) { err.textContent = "職缺描述內容太短，至少要有工作內容"; ta.focus(); return; }
    if (/[<>]/.test(title.value + company.value)) { err.textContent = "職缺名稱和公司名稱不能包含 < 或 >"; return; }
    const link = url.value.trim();
    if (link && !/^https?:\/\/\S+$/i.test(link)) { err.textContent = "職缺網址要以 http:// 或 https:// 開頭"; return; }
    go.disabled = true;
    go.textContent = "加入中⋯";
    try {
      const target = await post("/targets", { raw_text: t, source_url: link || null,
        title: title.value.trim() || null, company_name: company.value.trim() || null });
      pickTarget(target.id);
      await Promise.all([loadTargets(), loadMe()]);
      closeModal();
      renderSide();
      toast("已加入我的職缺，Ava 正在出題");
      if (after) after(target);
      else if (location.hash !== "#new") location.hash = "#new";
      else rerender();
    } catch (e) {
      go.disabled = false;
      go.textContent = "加入我的職缺";
      if (e.code === "INSUFFICIENT_CREDITS") {
        // 先把貼好的內容留著：儲值完回來時會自動打開「貼上新職缺」並填好（不會自動送出）
        try { sessionStorage.setItem("landing-jd", t); } catch { /* 無痕模式 */ }
        rememberReturn();
        insufficientDialog(e.details);
        return;
      }
      err.textContent = e.message;
    }
  } }, "加入我的職缺");
  openModal({ title: "貼上新職缺", cls: "sm", body: [
    h("p", { class: "muted" }, "加入「我的職缺」後，Ava 會整理工作內容與條件，並自動出第一組題目。"),
    h("div", { class: "jd-names" },
      h("label", { class: "cfield" }, h("span", { class: "k" }, "職缺名稱", h("small", null, "選填")), title),
      h("label", { class: "cfield" }, h("span", { class: "k" }, "公司名稱", h("small", null, "選填")), company)),
    h("label", { class: "cfield" }, h("span", { class: "k" }, "職缺描述內容", h("small", null, "名稱沒填的話，Ava 會從這裡整理出來")), ta),
    h("label", { class: "cfield" }, h("span", { class: "k" }, "職缺網址", h("small", null, "選填")), url), err,
    h("div", { class: "row", style: "justify-content:flex-end;align-items:center;margin-top:14px;gap:8px" },
      costTag("target_create", "加入後扣"),
      h("button", { class: "btn ghost", type: "button", onclick: closeModal }, "取消"), go),
  ] });
  title.focus();
  if (submit) go.click();
}

/** 「新增職缺」選單：貼上職缺或到職缺搜尋挑選。 */
export function addTargetMenuItems() {
  return [{ icon: "plus", label: "貼上職缺內容", v: "jd" },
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
