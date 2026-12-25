// 訪客點到要登入才能看的畫面（報告、履歷健檢、能力落差分析、職缺⋯）：先介紹這個功能能做什麼，想用再登入。
import { openLogin } from "../guest.js";
import { h, icon } from "../dom.js";
import { S } from "../store.js";
import { setHead } from "../ui.js";

const JOB = { icon: "target", title: "我的職缺",
  lead: "每個想應徵的職缺都有自己的題庫、面試建議和歷次報告，練習進度一目了然。",
  points: ["貼上職缺內容，Ava 會整理公司、職稱和條件，並自動出第一組題目", "題庫可以自己增刪修改、設定追問方式", "面試建議：這個職缺可能會問什麼、該準備哪些故事"] };

const INTRO = {
  bank: { icon: "book", title: "常用題目",
    lead: "每個職缺都會被問的題目（例如自我介紹、離職原因）放這裡，不用每個職缺重複輸入。",
    points: ["一題一題加入，或一次貼上整串題目", "加到全部職缺，或新增職缺時自動加入", "開始面試時選「常用題目」，只練這些題"] },
  report: { icon: "report", title: "面試報告",
    lead: "每場面試結束後，Ava 會逐題評分，告訴你哪裡說得好、哪裡可以更好。",
    points: ["每一題的分數和評分理由", "做得好的地方、可以加強的地方", "「可以這樣說」的示範回答，下次直接照著練"] },
  revise: { icon: "pencil", title: "履歷健檢",
    lead: "Ava 先用 HR 和用人主管的角度初篩你的履歷，告訴你會不會在第一關被刷、問題在哪，再給你一條一條的修改建議。",
    points: ["初篩判斷、HR 前 6 秒的印象、職缺關鍵字有沒有寫到", "問你幾個問題補上履歷沒寫的事，大多點一下就好", "每條建議都告訴你為什麼、怎麼改，附上範例寫法；想要也能直接改寫成新版"] },
  career: { icon: "brief", title: "能力落差分析",
    lead: "拿你的履歷比對想應徵的職缺，看還差什麼、該先補哪些。",
    points: ["整體準備度和每個職缺的契合度", "優勢、缺口和背後的原因", "可以打勾的準備計畫，一步一步補上"] },
  targets: JOB, questions: JOB, prep: JOB,
  chat: { icon: "mic", title: "語音面試",
    lead: "跟 AI 面試官 Ava 用講的練習，像真的面試一樣。",
    points: ["「依題目」一題一題按麥克風回答", "「Live 對談」像真人一樣自由聊、可以隨時插話", "結束後馬上拿到逐題評分和改善建議"] },
};

export function render(view) {
  const it = INTRO[S.route] || INTRO.chat;
  setHead(it.icon, it.title);
  view.append(h("div", { class: "guest-intro" },
    h("span", { class: "gi-ic", "aria-hidden": "true" }, icon(it.icon, 26)),
    h("h1", null, it.title),
    h("p", { class: "muted" }, it.lead),
    h("ul", null, it.points.map((p) => h("li", null, icon("check", 16), h("span", null, p)))),
    h("div", { class: "row gi-act" },
      h("button", { class: "btn pri", type: "button", onclick: () => openLogin({ reason: `登入後就能使用「${it.title}」。` }) }, "登入後開始使用"),
      h("a", { class: "btn out", href: "#new" }, "先看看怎麼開始面試")),
    h("p", { class: "faint" }, "還沒有帳號也沒關係，用 Google 登入只要幾秒。")));
}
