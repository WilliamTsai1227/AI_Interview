// 一鍵匯入（書籤小工具）：使用者在任何職缺頁（104、CakeResume、LinkedIn、公司官網）按書籤列上的「存到 AI Interview」，
// 小工具在他自己的瀏覽器讀出這一頁（已經載入完成、通過網站的驗證），開新分頁到 #import/{資料}，這裡直接加入「我的職缺」。
// 我們的伺服器不連那些網站；讀的是使用者自己正在看的頁面，跟他自己複製貼上是同一件事。
//
// 安全：任何網站都能開 #import/… 的網址，所以小工具裡帶一把這個瀏覽器專屬的鑰匙（localStorage），
// 對得上才直接加入（會扣點）；對不上（別的網站假造、換了瀏覽器、清過資料）就打開「新增職缺」讓使用者確認。
import { post } from "../api.js";
import { h, icon } from "../dom.js";
import { isGuest, openLogin } from "../guest.js";
import { mobile, renderSide } from "../shell.js";
import { loadMe, loadTargets, pickTarget, S } from "../store.js";
import { closeModal, copyText, openModal, toast } from "../ui.js";
import { openJd } from "./jd.js";
import { costTag, insufficientDialog, rememberReturn } from "./wallet.js";

const KEY = "aii-import-key";
const PENDING = "pending-import";      // 訪客按了小工具：登入後接著加入
const PREFIX = "#import/";

function key() {
  try {
    let k = localStorage.getItem(KEY);
    if (!k) {
      k = [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
      localStorage.setItem(KEY, k);
    }
    return k;
  } catch { return ""; }
}

/** 書籤小工具的程式（javascript: 網址）。有反白選取超過 200 字就只送選取的部分。 */
export function bookmarkletHref() {
  const code = `(()=>{try{var B=${JSON.stringify(location.origin)},K=${JSON.stringify(key())};`
    + `var L=[].slice.call(document.querySelectorAll('script[type="application/ld+json"]')).map(function(s){return s.textContent||""})`
    + `.filter(function(t){return /JobPosting/.test(t)}).slice(0,3).map(function(t){return t.slice(0,20000)});`
    + `var S=String(window.getSelection()||"").trim();var X=(S.length>200?S:(document.body&&document.body.innerText)||"").slice(0,15000);`
    + `var D={v:1,k:K,u:location.href,t:(document.title||"").slice(0,300),l:L,x:X};`
    + `window.open(B+"/${PREFIX}"+encodeURIComponent(JSON.stringify(D)),"_blank")}`
    + `catch(e){alert("AI Interview 一鍵匯入失敗："+e.message)}})()`;
  return `javascript:${encodeURIComponent(code)}`;
}

/** 網址是 #import/… 就取出資料並把網址換成 #new（不留在瀏覽紀錄）；不是就回 null。 */
export function takeImportHash() {
  if (!location.hash.startsWith(PREFIX)) return null;
  const raw = location.hash.slice(PREFIX.length);
  history.replaceState(null, "", "#new");
  try { return JSON.parse(decodeURIComponent(raw)); } catch { return { bad: true }; }
}

/** 登入後：接著加入訪客時按小工具帶來的職缺。 */
export function resumeImport() {
  if (isGuest()) return;
  let d = null;
  try { d = JSON.parse(sessionStorage.getItem(PENDING) || "null"); sessionStorage.removeItem(PENDING); } catch { /* 無痕模式 */ }
  if (d) handleImport(d);
}

export async function handleImport(d) {
  if (!d || d.v !== 1) { toast("一鍵匯入的資料不完整，請回到職缺頁再按一次"); return; }
  const page = { url: String(d.u || "").slice(0, 2000), title: String(d.t || "").slice(0, 500),
    ld: Array.isArray(d.l) ? d.l.slice(0, 20).map(String) : [], text: String(d.x || "").slice(0, 60000) };
  if (isGuest()) {
    try { sessionStorage.setItem(PENDING, JSON.stringify(d)); } catch { /* 無痕模式：登入後要再按一次 */ }
    openLogin({ reason: "登入後就會把這個職缺加入「我的職缺」，AI 會馬上開始出題。" });
    return;
  }
  let r;
  try {
    r = await post("/targets/import-page", page);
  } catch (e) {
    openJd({ text: page.text.slice(0, 20000), url: page.url });
    toast(e.message || "讀不到職缺內容，請確認後再加入");
    return;
  }
  const dup = r.source_url && (S.targets || []).find((t) => t.job?.source_url === r.source_url);
  if (dup) {
    pickTarget(dup.id);
    location.hash = `#targets/${dup.id}`;
    toast("這個職缺已經在「我的職缺」裡了");
    return;
  }
  const fill = { text: r.raw_text, url: r.source_url, title: r.title, company: r.company_name };
  if (!d.k || d.k !== key()) {
    openJd(fill);
    toast("請確認職缺內容，再按「加入我的職缺」");
    return;
  }
  toast("正在加入「我的職缺」⋯");
  try {
    const t = await post("/targets", { raw_text: r.raw_text, source_url: r.source_url || null,
      title: r.title || null, company_name: r.company_name || null });
    pickTarget(t.id);
    await Promise.all([loadTargets(), loadMe()]);
    renderSide();
    location.hash = `#targets/${t.id}`;
    toast("已加入我的職缺，AI 正在出題");
  } catch (e) {
    if (e.code === "INSUFFICIENT_CREDITS") {
      try { sessionStorage.setItem("landing-jd", r.raw_text); } catch { /* 無痕模式 */ }
      rememberReturn();
      insufficientDialog(e.details);
      return;
    }
    openJd(fill);
    toast(e.message || "加入失敗，請再試一次");
  }
}

const mac = () => /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

/** 安裝引導：顯示書籤列 → 把按鈕拖上去 → 到職缺頁按一下。 */
export function openImportGuide() {
  const href = bookmarkletHref();
  const kbd = (...keys) => keys.flatMap((k, i) => [i ? " + " : null, h("kbd", null, k)]);
  const btn = h("a", { class: "bm-btn", href, draggable: "true", title: "把我拖到書籤列",
    onclick: (e) => { e.preventDefault(); toast("請按住這個按鈕，拖到瀏覽器上方的書籤列（不是用點的）"); } },
  icon("plus"), "存到 AI Interview");
  const step = (n, title, ...body) => h("li", { class: "bm-step" }, h("span", { class: "bm-n" }, String(n)),
    h("div", null, h("b", null, title), ...body));
  openModal({ title: "一鍵匯入職缺（設定一次就好）", cls: "sm", body: [
    mobile() ? h("p", { class: "form-err" }, "手機瀏覽器不支援書籤小工具，請在電腦上設定；手機可以先把職缺內容貼上。") : null,
    h("p", { class: "muted" }, "設定好之後，在 104、CakeResume、LinkedIn 或公司官網打開職缺頁，按一下書籤列上的按鈕，職缺就會直接加入「我的職缺」。"),
    h("ol", { class: "bm-steps" },
      step(1, "打開瀏覽器的書籤列",
        h("p", null, "按 ", ...kbd(mac() ? "⌘" : "Ctrl", "Shift", "B"), "，網址列下方會出現一條書籤列。已經看得到就跳過這步。"),
        h("p", { class: "faint" }, "Chrome、Edge、Safari、Firefox 都是這個快捷鍵。")),
      step(2, "把下面的按鈕拖到書籤列上",
        h("div", { class: "bm-drag" }, btn, h("span", { class: "faint" }, "← 按住，拖到書籤列再放開")),
        h("details", { class: "bm-alt" }, h("summary", null, "拖不過去？改用手動新增"),
          h("ol", null,
            h("li", null, "按這裡 ", h("button", { class: "linkb", type: "button", onclick: () => copyText(href, "已複製，接著到書籤列新增書籤") }, "複製程式碼")),
            h("li", null, "在書籤列上按右鍵 →「新增網頁」（Safari：先把任何網頁加入書籤，再編輯它）"),
            h("li", null, "名稱填「存到 AI Interview」，網址貼上剛剛複製的內容，儲存")))),
      step(3, "到職缺頁按一下",
        h("p", null, "打開任何一個職缺頁，按書籤列上的「存到 AI Interview」，會開新分頁並直接加入「我的職缺」、開始出題。"),
        h("p", { class: "faint" }, "每加入一個職缺 ", costTag("target_create", "扣"), "。頁面上有反白選取文字的話，只會匯入選取的部分。"))),
    h("div", { class: "row", style: "justify-content:flex-end;margin-top:14px" },
      h("button", { class: "btn pri", type: "button", onclick: () => closeModal() }, "完成")),
  ] });
}
