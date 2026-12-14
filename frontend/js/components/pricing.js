// 方案與點數：看價格、購買方案（月繳／年繳）或加購點數。付款走藍新幕前支付（一次付清，不會自動續扣）：
// 後端建立訂單並加密 → 這裡組一個表單 POST 到藍新付款頁 → 付款後藍新把使用者導回 /?payment=訂單編號（main.js 顯示結果）。
import { get, post } from "../api.js";
import { dots, h, icon, replace } from "../dom.js";
import { requireLogin } from "../guest.js";
import { fmtDay, S } from "../store.js";
import { errorToast, openModal, seg } from "../ui.js";

let cycle = "month";
const fmt = (n) => (Math.round((n || 0) * 10) / 10).toLocaleString();

/** reason：為什麼打開（例如點數用完），顯示在最上面。 */
export async function openPricing({ reason } = {}) {
  const s = openModal({ title: "方案與點數", cls: "pricing-modal", body: [h("div", { class: "center-load" }, dots())] });
  const box = s.querySelector(".mbody");
  let data;
  try { data = await get("/billing/products"); } catch (e) { errorToast(e); return; }
  const draw = () => replace(box, view(data, draw, reason));
  draw();
}

function view(data, draw, reason) {
  const usage = S.me?.usage;
  const cur = S.guest ? "free" : S.me?.membership?.plan || "free";
  const plans = data.items.filter((p) => p.kind === "plan" && p.code.endsWith(cycle === "year" ? "_year" : "_month"));
  const packs = data.items.filter((p) => p.kind === "credits");
  const card = (title, price, unit, lines, action, on) => h("div", { class: `pr-card${on ? " on" : ""}` },
    h("div", { class: "pr-h" }, h("b", null, title), on ? h("span", { class: "badge" }, "目前方案") : null),
    h("div", { class: "pr-price" }, price, unit ? h("small", null, unit) : null),
    h("ul", null, lines.filter(Boolean).map((l) => h("li", null, icon("check", 14), h("span", null, l)))),
    action);
  const buy = (p, label) => h("button", { class: "btn pri sm", type: "button", disabled: !data.enabled,
    onclick: (e) => checkout(p, e.currentTarget) }, label);
  const live = (m) => (m == null ? "Live 對談不限長度" : m === 0 ? "不含 Live 對談" : `Live 對談最長 ${m} 分鐘`);
  const pts = (c) => (c == null ? "每月點數不限" : `每月 ${fmt(c)} 點`);
  // 後端依每月點數與扣點預估算出「約幾場」：管理後台改點數後這裡會跟著變
  const about = (e) => {
    if (!e || e.interviews < 1) return null;
    const lv = e.live > 0 ? `，或 ${e.live} 場${e.live_minutes && e.live_minutes < 15 ? "快速 " : ""}Live` : "";
    return `約 ${e.interviews} 場標準面試${lv}`;
  };
  const free = data.free || { name: "Free", monthly_credits: 25, live_max_minutes: 8, estimate: null };
  return [
    reason ? h("p", { class: "pr-reason" }, reason) : null,
    !S.guest && usage?.credits_limit != null ? h("p", { class: "muted pr-now" },
      `本月剩 ${fmt(usage.credits_remaining)} 點` + (usage.bonus_credits > 0 ? `（含加購 ${fmt(usage.bonus_credits)} 點）` : "")
        + (S.me?.membership?.plan_expires_at ? `・方案 ${fmtDay(S.me.membership.plan_expires_at)} 到期` : "")) : null,
    h("div", { class: "row pr-cycle" }, seg([["month", "月繳"], ["year", "年繳 8 折"]], cycle, (v) => { cycle = v; draw(); }, "付款週期")),
    h("div", { class: "pr-grid" },
      card(free.name, "NT$0", null, [pts(free.monthly_credits), about(free.estimate), live(free.live_max_minutes)], null, cur === "free"),
      plans.map((p) => card(p.plan_name, `NT$${p.amount_twd.toLocaleString()}`, cycle === "year" ? "／年" : "／30 天",
        [pts(p.monthly_credits), about(p.estimate), cycle === "year" ? `平均每月 NT$${Math.round(p.amount_twd / 12)}` : null, live(p.live_max_minutes)],
        buy(p, cur === p.plan_code ? "續購" : "購買"), cur === p.plan_code))),
    packs.length ? h("div", { class: "pr-pack" },
      packs.map((p) => h("div", { class: "pr-pack-i" },
        h("span", null, h("b", null, p.name), h("small", { class: "faint" }, "每月點數用完後才扣，不會每月重置")),
        h("span", { class: "pr-pack-p" }, `NT$${p.amount_twd}`), buy(p, "加購")))) : null,
    h("p", { class: "faint pr-note" }, data.enabled
      ? "一次付清，不會自動續扣。續購同一個方案會從到期日往後延；換成較高的方案從今天開始算，原方案剩下的天數不退費。"
      : "線上付款準備中，目前還不能購買。"),
    // 退款政策的 7 天鑑賞期例外要「付款前同意」：放在購買按鈕附近
    h("p", { class: "faint pr-note" }, "付款即表示你同意",
      h("a", { href: "/terms", target: "_blank", rel: "noopener" }, "服務條款"), "與",
      h("a", { href: "/refund", target: "_blank", rel: "noopener" }, "退款政策"),
      "：付款後 7 天內、還沒開始使用可以全額退款；開始使用點數後即視為服務已提供。"),
  ];
}

async function checkout(p, btn) {
  if (requireLogin("登入後就能購買方案或加購點數。")) return;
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
