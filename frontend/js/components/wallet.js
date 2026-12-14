// 點數錢包：可用點數（購買／贈送分開、預扣中）、儲值、使用紀錄、扣點說明（功能價目表）。
// 付款走藍新幕前支付（一次付清，不會自動續扣）：先確認並勾選同意條款 → 後端建立訂單並加密 → 這裡組表單 POST 到藍新
// → 付款後藍新把使用者導回 /?payment=訂單編號（main.js 查訂單狀態，確認入帳後再顯示結果，不看網址判斷成功）。
// 規則（2026-12-15）：購買的點數永久有效；贈送的點數（註冊、加贈、邀請、活動）一年後過期，扣點時先扣會過期的。
import { get, post } from "../api.js";
import { dots, h, icon, replace } from "../dom.js";
import { requireLogin } from "../guest.js";
import { fmtDate, fmtDay, S } from "../store.js";
import { closeModal, errorToast, openModal } from "../ui.js";

const n = (v) => Math.max(0, Math.round(v || 0)).toLocaleString();
const RETURN_KEY = "ai-wallet-return";     // 付款前在哪一頁：付款完成後可以回去繼續原本的練習
const NOTES = { topup_starter: "適合第一次儲值", topup_practice: "適合近期持續練習", topup_intensive: "適合面試比較多的時候" };
const KIND = { grant: "入帳", charge: "使用", release: "結算返還", refund: "退回", adjust: "客服調整", expire: "到期" };

let ratesCache = null;
/** 功能價目表（扣點說明、開始前顯示費用）：同一個分頁只抓一次。 */
export function loadRates() {
  if (!ratesCache) ratesCache = get("/wallet/rates").catch((e) => { ratesCache = null; throw e; });
  return ratesCache;
}
export function resetRates() { ratesCache = null; }

/** 某個功能要扣幾點（例如 target_create → 6）；抓不到價目表時回 null。 */
export async function priceOf(key) {
  try { return (await loadRates()).items.find((i) => i.key === key)?.points ?? null; } catch { return null; }
}

/** 按鈕旁的小字「扣 6 點」：價目表載入後才填上，內部帳號不顯示。 */
export function costTag(key, prefix = "扣") {
  const el = h("span", { class: "cost-tag faint" });
  if (S.guest || S.me?.membership?.unlimited) return el;
  priceOf(key).then((p) => { if (p != null) replace(el, `${prefix} ${p} 點`); });
  return el;
}

/** 目前的點數：「可用 N 點・M 點 2027/12/14 到期」；內部帳號回「點數不限」。 */
export function balanceText(usage, membership) {
  if (!usage) return "";
  if (membership?.unlimited || usage.credits_remaining == null) return "點數不限";
  const nx = usage.next_expiry;
  return [`可用 ${n(usage.credits_remaining)} 點`, usage.held ? `預扣中 ${n(usage.held)} 點` : null,
    nx ? `${n(nx.points)} 點 ${fmtDay(nx.at)} 到期` : null].filter(Boolean).join("・");
}

/**
 * 打開錢包。tab：topup｜history｜rates；reason：為什麼打開（例如點數不夠），顯示在最上面；
 * need：還差幾點（預設選剛好夠的那一包）；success：付款完成後的結果（main.js 傳入）。
 */
export async function openWallet({ tab = "topup", reason, need, success } = {}) {
  const s = openModal({ title: "點數錢包", cls: "wallet-modal", body: [h("div", { class: "center-load" }, dots())] });
  const modal = s.querySelector(".modal");
  const box = s.querySelector(".mbody");
  let products, wallet = null;
  try {
    [products, wallet] = await Promise.all([get("/billing/products"), S.guest ? null : get("/wallet?opened=true")]);
  } catch (e) { errorToast(e); closeModal(); return; }
  const st = { tab, pick: defaultPack(products.items, need), more: null, items: null };
  const foot = h("div", { class: "wl-foot" });
  modal.append(foot);

  function draw() {
    const tabs = [["topup", "儲值點數"], ["history", "使用紀錄"], ["rates", "扣點說明"]];
    const tabBar = h("div", { class: "wl-tabs", role: "tablist", "aria-label": "點數錢包" }, tabs.map(([k, label]) =>
      h("button", { type: "button", role: "tab", id: `wlt-${k}`, "aria-selected": String(st.tab === k), "aria-controls": "wlPanel",
        tabindex: st.tab === k ? "0" : "-1", class: st.tab === k ? "on" : "",
        onclick: () => { st.tab = k; draw(); box.querySelector(`#wlt-${k}`)?.focus(); },
        onkeydown: (e) => {
          const i = tabs.findIndex(([x]) => x === k);
          const go = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
          if (!go) return;
          e.preventDefault();
          st.tab = tabs[(i + go + tabs.length) % tabs.length][0];
          draw();
          box.querySelector(`#wlt-${st.tab}`)?.focus();
        } }, label)));
    const panel = h("div", { id: "wlPanel", role: "tabpanel", "aria-labelledby": `wlt-${st.tab}` },
      st.tab === "topup" ? topup() : st.tab === "history" ? history() : rates());
    replace(box,
      success ? successBox(success, wallet) : null,
      reason ? h("p", { class: "pr-reason", role: "alert" }, reason) : null,
      balance(wallet), tabBar, panel);
    replace(foot, st.tab === "topup" ? footer() : null);
    foot.hidden = st.tab !== "topup";
  }

  function topup() {
    const card = (p) => {
      const on = st.pick?.code === p.code;
      return h("label", { class: `wl-pack${on ? " on" : ""}` },
        h("input", { type: "radio", name: "wlPack", value: p.code, checked: on, class: "wl-radio",
          onchange: () => { st.pick = p; draw(); box.querySelector(`input[value="${p.code}"]`)?.focus(); } }),
        h("span", { class: "wl-pack-h" }, h("b", null, p.name)),
        h("span", { class: "wl-pack-price" }, `NT$${p.amount_twd.toLocaleString()}`),
        h("span", { class: "wl-pack-pts" }, `${n(p.total)} 點`),
        h("span", { class: "wl-pack-sub" }, p.bonus ? `${n(p.credits)} 點 ＋ 贈送 ${n(p.bonus)} 點` : "基本儲值・無加贈"),
        NOTES[p.code] ? h("span", { class: "wl-pack-note faint" }, NOTES[p.code]) : null);
    };
    const f = products.free;
    return [
      h("h3", { class: "wl-h" }, "選擇儲值金額"),
      h("p", { class: "muted wl-sub" }, "一次儲值，用多少扣多少。不需要訂閱，也不會自動扣款。"),
      h("div", { class: "wl-packs", role: "radiogroup", "aria-label": "儲值方案" }, products.items.map(card)),
      h("ul", { class: "wl-checks" }, ["購買的點數永久有效", "所有面試模式都能用點數", "開始前會先告訴你要扣幾點"]
        .map((t) => h("li", null, icon("check", 14), t))),
      need ? h("p", { class: "faint wl-need" }, `這次還差 ${n(need)} 點，已幫你選剛好夠的方案；也可以選其他方案。`) : null,
      f.signup_credits > 0 ? h("div", { class: "wl-free" },
        h("b", null, "免費體驗"),
        h("p", { class: "muted" }, `用 Google 登入（驗證 Email）後送 ${n(f.signup_credits)} 點，一年內有效，任何功能都能用。` +
          (f.invite_credits > 0 ? `填朋友的邀請碼、完成第一場面試，你和朋友再各拿 ${n(f.invite_credits)} 點。` : "")),
        f.live_max_minutes ? h("p", { class: "faint" }, `${f.name}的 Live 對談最長 ${f.live_max_minutes} 分鐘；買過點數就不限長度。`) : null) : null,
      faq(),
    ];
  }

  function footer() {
    const p = st.pick;
    if (!p) return null;
    return [
      h("div", { class: "wl-foot-row" },
        h("div", { class: "wl-foot-sum", "aria-live": "polite" },
          h("small", { class: "faint" }, `已選擇・${p.name}`),
          h("b", null, `${n(p.total)} 點・NT$${p.amount_twd.toLocaleString()}`)),
        products.enabled
          ? h("button", { class: "btn pri", type: "button", onclick: () => confirmPay(p) }, "前往付款")
          : h("button", { class: "btn pri", type: "button", disabled: true }, "線上付款準備中")),
      h("p", { class: "faint wl-foot-note" }, "一次性付款，由藍新金流處理，我們不會記錄你的卡號。"),
    ];
  }

  function confirmPay(p) {
    if (requireLogin("登入後就能儲值點數。")) return;
    const after = (wallet?.available || 0) + p.total;
    const agree = h("input", { type: "checkbox", id: "wlAgree" });
    const go = h("button", { class: "btn pri", type: "button", disabled: true, onclick: () => checkout(p, go) }, `付款 NT$${p.amount_twd.toLocaleString()}`);
    agree.addEventListener("change", () => { go.disabled = !agree.checked; });
    const row = (k, v) => h("div", { class: "wl-cf-row" }, h("span", { class: "muted" }, k), h("b", null, v));
    openModal({
      title: "確認付款", cls: "sm", onClose: () => openWallet({ tab: "topup", need }),
      body: [
        h("div", { class: "wl-cf" },
          row("方案", p.name),
          row("基本點數", `${n(p.credits)} 點（永久有效）`),
          p.bonus ? row("贈送點數", `${n(p.bonus)} 點（入帳後一年內有效）`) : null,
          row("付款金額", `NT$${p.amount_twd.toLocaleString()}（一次付清）`),
          row("付款後可用點數", `約 ${n(after)} 點`)),
        h("label", { class: "wl-agree" }, agree, h("span", null, "我已閱讀並同意",
          h("a", { href: "/terms", target: "_blank", rel: "noopener" }, "服務條款"), "與",
          h("a", { href: "/refund", target: "_blank", rel: "noopener" }, "退款政策"),
          "。點數只能在本平台使用，不能轉讓或換成現金（依法退款除外）。")),
        h("div", { class: "row", style: "justify-content:flex-end;margin-top:18px;gap:8px" },
          h("button", { class: "btn out", type: "button", onclick: () => openWallet({ tab: "topup", need }) }, "返回"), go),
      ],
    });
  }

  function history() {
    if (S.guest) return [h("p", { class: "muted wl-empty" }, "登入後就能看到點數的入帳與使用紀錄。")];
    if (st.items === null) {
      get("/wallet/transactions?limit=20").then((r) => { st.items = r.items; st.more = r.next; draw(); })
        .catch((e) => { st.items = []; errorToast(e); draw(); });
      return [h("div", { class: "center-load" }, dots())];
    }
    if (!st.items.length) return [h("p", { class: "muted wl-empty" }, "還沒有點數紀錄。")];
    const more = st.more ? h("button", { class: "btn out sm wl-more", type: "button", onclick: async (e) => {
      e.currentTarget.disabled = true;
      try {
        const r = await get(`/wallet/transactions?limit=20&before=${st.more}`);
        st.items = st.items.concat(r.items);
        st.more = r.next;
      } catch (err) { errorToast(err); }
      draw();
    } }, "載入更多") : null;
    return [h("ul", { class: "wl-tx" }, st.items.map(txRow)), more];
  }

  function rates() {
    const box2 = h("div", null, h("div", { class: "center-load" }, dots()));
    loadRates().then((r) => replace(box2, ratesView(r))).catch((e) => { errorToast(e); replace(box2); });
    return [box2];
  }

  draw();
}

/** 相容舊的呼叫（設定、選單、點數不夠）。 */
export const openPricing = (o) => openWallet(o);

function defaultPack(items, need) {
  if (!items.length) return null;
  if (need) return items.find((p) => p.total >= need) || items[items.length - 1];
  return items[0];
}

function balance(w) {
  if (!w) return h("div", { class: "wl-bal" }, h("div", null, h("small", { class: "muted" }, "可用點數"),
    h("p", { class: "muted" }, "登入後就能看到你的點數。")));
  if (w.unlimited) return h("div", { class: "wl-bal" }, h("div", null, h("small", { class: "muted" }, "可用點數"), h("b", { class: "wl-big" }, "不限")));
  const nx = w.next_expiry;
  return h("div", { class: "wl-bal", role: "status" },
    h("div", null,
      h("small", { class: "muted" }, "可用點數"),
      h("div", { class: "wl-big" }, h("b", null, n(w.available)), h("span", null, " 點")),
      h("div", { class: "wl-split" },
        h("span", null, "購買 ", h("b", null, `${n(w.paid)} 點`)),
        h("span", null, "贈送 ", h("b", null, `${n(w.gift)} 點`)),
        w.held ? h("span", null, "預扣中 ", h("b", null, `${n(w.held)} 點`)) : null),
      nx ? h("small", { class: "faint" }, `${n(nx.points)} 點贈送點數將在 ${fmtDay(nx.at)} 到期`) : null),
    h("span", { class: "wl-badge" }, "購買的點數永久有效"));
}

function successBox(o, w) {
  let back = null;
  try { back = sessionStorage.getItem(RETURN_KEY); sessionStorage.removeItem(RETURN_KEY); } catch { /* 無痕模式 */ }
  return h("div", { class: "wl-ok", role: "status" },
    h("b", null, `付款成功，已加入 ${n((o.credits || 0) + (o.bonus || 0))} 點`),
    w ? h("span", { class: "muted" }, `目前可用 ${n(w.available)} 點`) : null,
    h("div", { class: "row", style: "gap:8px;margin-top:8px" },
      back ? h("button", { class: "btn pri sm", type: "button", onclick: () => { closeModal(); location.hash = back; } }, "繼續原本的練習") : null,
      h("button", { class: "btn out sm", type: "button", onclick: () => openWallet({ tab: "history" }) }, "查看紀錄")));
}

function txRow(t) {
  const label = t.kind === "grant" ? (t.note || t.source_label || "入帳")
    : t.kind === "expire" ? (t.note || "贈送點數到期")
    : t.kind === "charge" ? (t.note || t.feature_label || "使用")
    : t.kind === "adjust" ? (t.note || "客服調整")
    : `${t.feature_label || ""}${t.feature_label ? "：" : ""}${t.note || KIND[t.kind]}`;
  const held = t.kind === "charge" && t.charge?.status === "held";
  const sub = [fmtDate(t.created_at), KIND[t.kind],
    held ? "預扣中，結束後依實際使用結算" : null,
    t.kind === "charge" && t.charge?.status === "settled" && t.charge.charged !== t.charge.held ? `實際扣 ${t.charge.charged} 點` : null,
    t.kind === "grant" && t.source && t.paid === false && t.expires_at ? `${fmtDay(t.expires_at)} 到期` : null,
    t.kind === "grant" && t.paid ? "永久有效" : null,
    t.order_no ? `訂單 ${t.order_no}` : null].filter(Boolean).join("・");
  return h("li", { class: "wl-tx-row" },
    h("span", { class: "wl-tx-l" }, h("b", null, label), h("small", { class: "faint" }, sub)),
    h("span", { class: "wl-tx-r" },
      h("b", { class: t.amount > 0 ? "plus" : "minus" }, `${t.amount > 0 ? "+" : "−"}${n(Math.abs(t.amount))}`),
      h("small", { class: "faint" }, `餘額 ${n(t.balance_after)}`)));
}

function ratesView(r) {
  const rows = r.items.map((i) => i.key === "live"
    ? h("li", { class: "wl-rate" }, h("span", null, h("b", null, i.name), h("small", { class: "faint" },
      `${i.desc}。基本 ${i.base} 點＋每分鐘 ${i.per_minute} 點，無條件進位。`)),
      h("span", { class: "wl-rate-p" }, i.options.map((o) => h("span", null, `${o.label} ${o.minutes} 分鐘：最多 ${o.max_points} 點`))))
    : h("li", { class: "wl-rate" }, h("span", null, h("b", null, i.name), h("small", { class: "faint" }, i.desc)),
      h("span", { class: "wl-rate-p" }, h("b", null, `${i.points} 點`))));
  return [
    h("p", { class: "muted wl-sub" }, "每個功能都是固定價格，開始前就會告訴你要扣幾點。"),
    h("ul", { class: "wl-rates" }, rows),
    h("ul", { class: "wl-rules" },
      h("li", null, "標準面試提前結束，只扣完成題數的比例；一題都沒答不扣點。"),
      h("li", null, "Live 對談開始前先預扣最高點數，結束後依實際通話時間結算，多的退回；沒有開口不扣點。"),
      h("li", null, "服務失敗（例如出題、分析失敗）會自動退回點數。"),
      h("li", null, "先扣會過期的贈送點數，購買的點數最後扣。")),
    h("h4", { class: "wl-h4" }, "不扣點"),
    h("ul", { class: "wl-free-list" }, r.free.map((t) => h("li", null, icon("check", 14), t))),
  ];
}

function faq() {
  const q = (title, ...body) => h("details", { class: "wl-faq" }, h("summary", null, title), h("p", { class: "muted" }, ...body));
  return h("div", { class: "wl-faqs" },
    q("點數有使用期限嗎？", "購買的點數永久有效。贈送的點數（註冊贈點、購買加贈、邀請獎勵、活動碼）從入帳起一年內有效，扣點時會先用快到期的。"),
    q("點數用完會自動扣款嗎？", "不會。每次儲值都是一次付清，不會訂閱或自動續扣；點數不夠時會先告訴你，不會直接開始。"),
    q("遇到系統故障或付款問題怎麼辦？", "服務失敗會自動退回點數。付款後點數沒入帳、重複付款或想退款，請依",
      h("a", { href: "/refund#contact", target: "_blank", rel: "noopener" }, "退款政策"), "的聯絡方式寫信給我們，我們會協助處理。"));
}

/** 點數不夠：說明還差幾點，可以儲值、改用點數夠的選項（onAlt）或取消。 */
export function insufficientDialog(d, { onAlt } = {}) {
  const alts = onAlt ? d.alternatives || [] : [];
  openModal({
    title: "點數不夠", cls: "sm",
    body: [
      h("p", null, `需要 ${n(d.required)} 點，你目前可用 ${n(d.available)} 點，還差 ${n(d.missing)} 點。`),
      !alts.length && d.feature === "interview" ? h("p", { class: "faint" }, "點數不夠時，還是可以查看以前的報告、題庫和面試建議。") : null,
      h("div", { class: "wl-ins" },
        h("button", { class: "btn pri", type: "button", onclick: () => { rememberReturn(); openWallet({ need: d.missing }); } }, "儲值點數"),
        alts.map((a) => h("button", { class: "btn out", type: "button", onclick: () => { closeModal(); onAlt(a); } },
          `改用${a.label}・${n(a.points)} 點`)),
        h("button", { class: "btn ghost", type: "button", onclick: () => closeModal() }, "取消")),
    ],
  });
}

/** 付款前記下目前的頁面：付款完成後可以「繼續原本的練習」。 */
export function rememberReturn() {
  try { sessionStorage.setItem(RETURN_KEY, location.hash || "#new"); } catch { /* 無痕模式 */ }
}

async function checkout(p, btn) {
  if (requireLogin("登入後就能儲值點數。")) return;
  btn.disabled = true;
  try {
    const r = await post("/billing/checkout", { product: p.code });
    try { if (!sessionStorage.getItem(RETURN_KEY)) sessionStorage.setItem(RETURN_KEY, location.hash || "#new"); } catch { /* 無痕模式 */ }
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
