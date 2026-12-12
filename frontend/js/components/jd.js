// 貼上新職缺：加入目標職缺後，Ava 自動出第一組題目並產生面試建議。
import { post } from "../api.js";
import { h } from "../dom.js";
import { rerender } from "../router.js";
import { renderSide } from "../shell.js";
import { feature, loadMe, loadTargets, pickTarget } from "../store.js";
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
  const ta = h("textarea", { class: "inp", rows: 9, style: "min-height:200px", "aria-label": "職缺內容", value: text || undefined,
    placeholder: "例如：\nSenior Frontend Engineer｜Acme Inc.\n工作內容：…\n條件要求：…" });
  const url = h("input", { class: "inp", type: "url", maxlength: 1000, "aria-label": "職缺網址",
    placeholder: "https://www.104.com.tw/job/…", style: "margin-top:6px", value: link0 || undefined });
  const err = h("div", { class: "form-err", role: "alert", style: "margin-top:8px" });
  const go = h("button", { class: "btn pri", type: "button", onclick: async () => {
    const t = ta.value.trim();
    if (t.length < 20) { err.textContent = "內容太短，至少要有職稱和工作內容"; return; }
    const link = url.value.trim();
    if (link && !/^https?:\/\/\S+$/i.test(link)) { err.textContent = "職缺網址要以 http:// 或 https:// 開頭"; return; }
    go.disabled = true;
    go.textContent = "加入中⋯";
    try {
      const target = await post("/targets", { raw_text: t, source_url: link || null });
      pickTarget(target.id);
      await Promise.all([loadTargets(), loadMe()]);
      closeModal();
      renderSide();
      toast("已加入我的職缺，Ava 正在出題");
      if (after) after(target);
      else if (location.hash !== "#new") location.hash = "#new";
      else rerender();
    } catch (e) {
      err.textContent = e.message;
      go.disabled = false;
      go.textContent = "加入我的職缺";
    }
  } }, "加入我的職缺");
  openModal({ title: "貼上新職缺", cls: "sm", body: [
    h("p", { class: "muted", style: "margin-bottom:12px" }, "把職缺內容整段貼上就好。Ava 會整理出公司、職稱、工作內容與條件，加入「我的職缺」，並自動出第一組題目。"),
    ta,
    h("label", { class: "sub-h", style: "display:block;margin-top:14px" }, "職缺網址（選填）"), url, err,
    h("div", { class: "row", style: "justify-content:flex-end;margin-top:14px" },
      h("button", { class: "btn ghost", type: "button", onclick: closeModal }, "取消"), go),
  ] });
  ta.focus();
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
