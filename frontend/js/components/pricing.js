// 購買點數：看點數包價格、目前剩幾點與到期日、購買。付款走藍新幕前支付（一次付清，不會自動續扣）：
// 後端建立訂單並加密 → 這裡組一個表單 POST 到藍新付款頁 → 付款後藍新把使用者導回 /?payment=訂單編號（main.js 顯示結果）。
// 購買制：沒有每月點數，每一筆點數從入帳起一年後過期，先扣最早到期的。
import { get, post } from "../api.js";
import { dots, h, icon, replace } from "../dom.js";
import { requireLogin } from "../guest.js";
import { fmtDay, S } from "../store.js";
import { errorToast, openModal } from "../ui.js";

const fmt = (n) => (Math.round((n || 0) * 10) / 10).toLocaleString();

/** reason：為什麼打開（例如點數用完），顯示在最上面。 */
export async function openPricing({ reason } = {}) {
  const s = openModal({ title: "購買點數", cls: "pricing-modal", body: [h("div", { class: "center-load" }, dots())] });
  const box = s.querySelector(".mbody");
  let data;
  try { data = await get("/billing/products"); } catch (e) { errorToast(e); return; }
  replace(box, view(data, reason));
}

/** 目前的點數：「剩 N 點・M 點 2027/12/14 到期」；內部帳號回「點數不限」。 */
export function balanceText(usage, membership) {
  if (!usage) return "";
  if (membership?.unlimited || usage.credits_remaining == null) return "點數不限";
  const nx = usage.next_expiry;
  return [`剩 ${fmt(Math.max(0, usage.credits_remaining))} 點`,
    nx ? `${fmt(nx.credits)} 點 ${fmtDay(nx.at)} 到期` : null].filter(Boolean).join("・");
}

// 後端依點數與扣點預估算出「約幾次」：管理後台改價格或扣點預估後這裡會跟著變
function about(e) {
  if (!e) return [];
  return [e.interviews > 0 ? `約 ${e.interviews} 場標準面試` : null,
    e.career > 0 ? `或 ${e.career} 次能力落差分析` : null,
    e.live > 0 ? `或 ${e.live} 場 ${e.live_minutes} 分鐘 Live 面試` : null];
}

function view(data, reason) {
  const best = data.items.reduce((a, p) => (!a || p.per_credit_twd < a.per_credit_twd ? p : a), null);
  const card = (p) => h("div", { class: `pr-card${p === best && data.items.length > 1 ? " on" : ""}` },
    h("div", { class: "pr-h" }, h("b", null, p.name), p === best && data.items.length > 1 ? h("span", { class: "badge" }, "最划算") : null),
    h("div", { class: "pr-price" }, `NT$${p.amount_twd.toLocaleString()}`, h("small", null, `每點約 NT$${p.per_credit_twd.toFixed(2)}`)),
    h("ul", null, about(p.estimate).filter(Boolean).map((l) => h("li", null, icon("check", 14), h("span", null, l)))),
    h("button", { class: "btn pri sm", type: "button", disabled: !data.enabled, onclick: (e) => checkout(p, e.currentTarget) }, "購買"));
  const f = data.free;
  const days = data.valid_days || 365;
  const years = days % 365 === 0 ? `${days / 365} 年` : `${days} 天`;
  return [
    reason ? h("p", { class: "pr-reason" }, reason) : null,
    !S.guest && S.me?.usage ? h("p", { class: "muted pr-now" }, `你目前：${balanceText(S.me.usage, S.me.membership)}`) : null,
    h("div", { class: "pr-grid" }, data.items.map(card)),
    h("div", { class: "pr-pack" },
      h("div", { class: "pr-pack-i" }, h("span", null,
        h("b", null, f.name),
        h("small", { class: "faint" }, [f.signup_credits > 0 ? `註冊送 ${fmt(f.signup_credits)} 點` : null,
          f.invite_credits > 0 ? `用朋友的邀請碼再送 ${fmt(f.invite_credits)} 點` : null,
          f.live_max_minutes === 0 ? "不含 Live 面試" : f.live_max_minutes != null ? `Live 面試最長 ${f.live_max_minutes} 分鐘` : null,
          "買過點數就成為付費會員，Live 面試不限長度"].filter(Boolean).join("・"))))),
    h("p", { class: "faint pr-note" }, data.enabled
      ? `點數從購買日起 ${years}內有效，扣點時先用最早到期的。一次付清，不會自動續扣。`
      : "線上付款準備中，目前還不能購買。"),
    // 退款政策的 7 天鑑賞期例外要「付款前同意」：放在購買按鈕附近
    h("p", { class: "faint pr-note" }, "付款即表示你同意",
      h("a", { href: "/terms", target: "_blank", rel: "noopener" }, "服務條款"), "與",
      h("a", { href: "/refund", target: "_blank", rel: "noopener" }, "退款政策"),
      "：付款後 7 天內、這次買的點數還沒用過可以全額退款；開始使用後即視為服務已提供。"),
  ];
}

async function checkout(p, btn) {
  if (requireLogin("登入後就能購買點數。")) return;
  btn.disabled = true;
  try {
    const r = await post("/billing/checkout", { product: p.code });
    // 送到藍新付款頁：一般的表單 POST（整頁跳轉），付款完成後藍新會導回來
    const form = h("form", { method: "POST", action: r.action, hidden: true },
      Object.entries(r.fields).map(([name, value]) => h("input", { type: "hidden", name, value })));
    document.body.append(form);
    form.submit();
  } catch (e) {
    errorToast(e);
    btn.disabled = false;
  }
}
