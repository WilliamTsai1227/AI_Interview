// 懸浮 AI 助理：右下角的圓形按鈕，用對話找職缺、挑一個開始練習面試（spec/features/assistant.md）。
// AI 只查資料；加入職缺、開始面試、前往應徵都由使用者按卡片上的按鈕。對話只存在這個分頁（sessionStorage）。
import { post } from "../api.js";
import { $, dots, h, icon, onEnter, replace, trackComposition } from "../dom.js";
import { feature, pickTarget } from "../store.js";
import { errorToast, logo } from "../ui.js";
import { ensureTarget, openJob } from "./job.js";

const KEY = "ai-assistant";
const SEND = 12;          // 每次只送最近幾則給後端
const SUGGEST = ["幫我找外商的後端職缺", "有哪些可以遠端的職缺？", "我想練習面試"];
const HIDE_ON = ["#chat"];   // 面試進行中不顯示

let msgs = [];
try { msgs = JSON.parse(sessionStorage.getItem(KEY) || "[]"); } catch { /* 無痕模式 */ }
let fab, panel, log, input, sendBtn, busy = false;

const save = () => { try { sessionStorage.setItem(KEY, JSON.stringify(msgs.slice(-30))); } catch { /* ignore */ } };
// 多地點的職缺（例如「Hong Kong; Taiwan」）優先顯示台灣那一段
const where = (j) => { const xs = (j.location_text || "").split(/[,;，、]/).map((x) => x.trim()).filter(Boolean); return j.city || (xs.find((x) => /taiwan|taipei|台/i.test(x)) || xs[0] || "").slice(0, 16); };
const place = (j) => [j.company_name, where(j), j.match_score != null ? `${j.match_score}% 契合` : null].filter(Boolean).join("・");

function go(hash) {
  close();
  location.hash = hash;
}

function jobCard(j) {
  return h("div", { class: "as-card" },
    h("button", { class: "as-card-hd", type: "button", onclick: () => openJob(j.id) },
      logo(j.logo_text, 36), h("span", null, h("b", null, j.title), h("small", null, place(j)))),
    h("div", { class: "as-card-act" },
      h("button", { class: "btn pri sm", type: "button", onclick: async (e) => {
        e.currentTarget.disabled = true;
        try { pickTarget(await ensureTarget(j)); go("#new"); } catch (err) { errorToast(err); e.currentTarget.disabled = false; }
      } }, icon("mic"), "練習面試"),
      h("button", { class: "btn out sm", type: "button", onclick: () => openJob(j.id) }, "詳情"),
      j.source_url ? h("a", { class: "btn out sm", href: j.source_url, target: "_blank", rel: "noopener noreferrer" }, "前往應徵 ↗") : null));
}

function targetCard(t) {
  return h("div", { class: "as-card" },
    h("a", { class: "as-card-hd", href: `#targets/${t.id}`, onclick: close },
      logo((t.job.company_name || "?").slice(0, 1).toUpperCase(), 36),
      h("span", null, h("b", null, t.job.title), h("small", null, t.job.company_name))),
    h("div", { class: "as-card-act" },
      h("button", { class: "btn pri sm", type: "button", onclick: () => { pickTarget(t.id); go("#new"); } }, icon("mic"), "開始面試"),
      h("button", { class: "btn out sm", type: "button", onclick: () => go(`#prep/${t.id}`) }, "面試建議")));
}

function bubble(m) {
  const cards = [...(m.jobs || []).map(jobCard), ...(m.targets || []).map(targetCard)];
  return h("div", { class: `as-msg ${m.role === "user" ? "me" : "ava"}` },
    h("p", null, m.content),
    cards.length ? h("div", { class: "as-cards" }, cards) : null);
}

function draw() {
  const kids = msgs.length ? msgs.map(bubble) : [
    h("div", { class: "as-hello" }, h("p", null, "嗨，我是 AI 助理。告訴我你想找什麼樣的工作，我幫你挑職缺；想練習面試也可以直接說。"),
      h("p", { class: "faint" }, "我不會替你投遞，應徵都在公司原始的職缺頁由你自己送出。"))];
  if (busy) kids.push(h("div", { class: "as-msg ava" }, dots()));
  const chips = !msgs.length && !busy ? h("div", { class: "as-chips" }, SUGGEST.map((s) => h("button", { type: "button", onclick: () => send(s) }, s))) : null;
  replace(log, kids, chips);
  // 新回覆從開頭讀起（卡片很長時捲到底會看不到 AI 說了什麼）
  const last = log.querySelector(".as-msg.ava:last-of-type");
  if (last && !busy && msgs.at(-1)?.role === "assistant") log.scrollTop = last.offsetTop - log.offsetTop - 8;
  else log.scrollTop = log.scrollHeight;
  sendBtn.disabled = busy;
}

async function send(text) {
  text = (text ?? input.value).trim();
  if (!text || busy) return;
  input.value = "";
  msgs.push({ role: "user", content: text });
  busy = true;
  draw();
  try {
    const r = await post("/assistant/chat", { messages: msgs.slice(-SEND).map(({ role, content }) => ({ role, content: content.slice(0, 2000) })) });
    msgs.push({ role: "assistant", content: r.reply, jobs: r.jobs, targets: r.targets });
  } catch (e) {
    msgs.pop();
    input.value = text;
    errorToast(e);
  }
  busy = false;
  save();
  draw();
  input.focus();
}

function open() {
  panel.hidden = false;
  fab.setAttribute("aria-expanded", "true");
  draw();
  input.focus();
}

function close() {
  if (!panel || panel.hidden) return;
  panel.hidden = true;
  fab.setAttribute("aria-expanded", "false");
  fab.focus({ preventScroll: true });
}

function sync() {
  const hide = !feature("job_search") || HIDE_ON.some((p) => location.hash.startsWith(p));
  fab.hidden = hide;
  if (hide) close();
}

/** 進入 App 後呼叫一次；職缺搜尋關閉時不顯示（助理靠職缺庫運作）。 */
export function mountAssistant() {
  if (fab) { sync(); return; }
  input = trackComposition(h("textarea", { rows: "1", placeholder: "想找什麼工作？", "aria-label": "傳訊息給 AI", maxlength: "2000",
    onkeydown: onEnter(() => send(), { allowShift: true }) }));
  sendBtn = h("button", { class: "ib as-send", type: "button", "aria-label": "送出", onclick: () => send() }, icon("up"));
  log = h("div", { class: "as-log", "aria-live": "polite" });
  panel = h("section", { class: "as-panel", id: "assistant", hidden: true, role: "dialog", "aria-label": "求職 AI 助理",
    onkeydown: (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } } },
    h("header", { class: "as-head" },
      h("span", { class: "as-av", "aria-hidden": "true" }, "AI"),
      h("span", { class: "as-ttl" }, h("b", null, "AI 助理"), h("small", null, "找職缺・練習面試")),
      h("button", { class: "ib sm", type: "button", "aria-label": "清除對話", title: "清除對話",
        onclick: () => { msgs = []; save(); draw(); input.focus(); } }, icon("redo")),
      h("button", { class: "ib sm", type: "button", "aria-label": "關閉", onclick: close }, icon("x"))),
    log,
    h("div", { class: "as-input" }, input, sendBtn));
  fab = h("button", { class: "as-fab", type: "button", "aria-label": "求職 AI 助理", "aria-controls": "assistant", "aria-expanded": "false",
    onclick: () => (panel.hidden ? open() : close()) }, icon("chat"));
  $("#app").append(fab, panel);
  window.addEventListener("hashchange", sync);
  sync();
}
