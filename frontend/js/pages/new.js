// 新面試：選目標職缺、履歷、長度／風格／語言 → 開始面試（先取得麥克風權限，再建立場次）。
import { get, post } from "../api.js";
import { addTargetMenuItems, onAddTargetPick, openJd } from "../components/jd.js";
import { openSettings } from "../components/settings.js";
import { insufficientDialog, loadRates, openWallet, rememberReturn } from "../components/wallet.js";
import { requireLogin } from "../guest.js";
import { tourWelcome } from "../components/tours.js";
import { h, icon, replace, skel } from "../dom.js";
import { requestMic } from "../interview/recorder.js";
import { renderSide } from "../shell.js";
import { DIFF, EST, feature, fuExpected, LANGS, loadMe, loadResumes, loadTargets, MODES, PERSONAS, pickTarget, prefs, S, VOICE_MODES } from "../store.js";
import { confirmBox, errorToast, openMenu, seg, setHead, toast } from "../ui.js";

const SETUP_KEY = "ai-new-setup";

// 開始前先告訴使用者這場要扣幾點（後端開始時會再檢查一次）
function costLine(st, live) {
  const left = S.me?.usage?.credits_remaining;
  if (!st.rates || S.me?.membership?.unlimited || left == null) return null;
  const items = Object.fromEntries(st.rates.items.map((i) => [i.key, i]));
  const pts = live ? items.live?.options.find((o) => o.length === st.mode)?.max_points : items[`interview_${st.mode}`]?.points;
  if (pts == null) return null;
  const text = live ? `開始時先預扣 ${pts} 點，結束後依實際通話時間結算，多的退回` : `這場會扣 ${pts} 點；提前結束只扣完成題數的比例`;
  const short = pts - left;
  return h("div", { class: "su-cost" },
    h("span", null, text),
    h("span", { class: "faint", style: "display:block" }, short > 0 ? `你目前可用 ${left} 點，還差 ${short} 點・` : `目前可用 ${left} 點・`,
      h("button", { class: "linkb", type: "button", onclick: () => openWallet({ tab: short > 0 ? "topup" : "rates", need: short > 0 ? short : undefined }) },
        short > 0 ? "儲值點數" : "扣點說明")));
}

export async function render(view, _arg, ctx) {
  setHead(null, "開始面試");
  const p = prefs();
  const st = { mode: p.default_length, persona: p.default_persona, lang: p.default_language, voice: p.default_voice_mode, more: true, questions: null, busy: false,
    src: "all", bank: [], rates: null };     // src：all 題庫照順序；mine 只問這個職缺裡自己加的題目；bank 只問常用題目
  // 點數不夠去儲值前記下的設定：付款完成回來時還原（不會自動開始，要使用者自己按）
  try {
    const saved = JSON.parse(sessionStorage.getItem(SETUP_KEY) || "null");
    sessionStorage.removeItem(SETUP_KEY);
    if (saved) Object.assign(st, { mode: saved.mode, persona: saved.persona, lang: saved.lang, voice: saved.voice, src: saved.src });
  } catch { /* 無痕模式 */ }
  if (!S.guest) loadRates().then((r) => { st.rates = r; if (root.isConnected) draw(); }).catch(() => {});
  let poll = null;
  const root = h("div", { class: "setup-wrap" });
  view.append(root);
  if (!S.guest) try { await loadResumes(); } catch { S.resumes = []; }
  async function loadBank() {
    if (S.guest) return;
    try { st.bank = (await get("/me/questions")).items; } catch { st.bank = []; }
  }

  const targets = () => S.targets || [];
  const current = () => targets().find((t) => t.id === S.job) || targets()[0];

  async function loadQuestions() {
    const t = current();
    if (!t) { st.questions = []; return; }
    try { st.questions = (await get(`/targets/${t.id}/questions`)).items; } catch { st.questions = []; }
  }

  function schedulePoll() {
    clearTimeout(poll);
    const t = current();
    if (t && t.question_set.status === "preparing") {
      poll = setTimeout(async () => {
        if (!ctx.isCurrent()) return;
        await loadTargets();
        await loadQuestions();
        if (ctx.isCurrent()) { draw(); schedulePoll(); }
      }, 2000);
    }
  }

  function draw() {
    const tg = targets();
    const has = tg.length > 0;
    const t = current();
    if (t) pickTarget(t.id);
    const n = MODES[st.mode].n;
    const mineAll = (st.questions || []).filter((q) => q.source === "user");
    if (st.src === "mine" && st.questions !== null && !mineAll.length) st.src = "all";     // 換了職缺、新職缺沒有自己的題目
    if (st.src === "bank" && !st.bank.length) st.src = "all";       // 常用題目都刪掉了
    const fromBank = st.src === "bank";
    const mine = st.src === "mine" || fromBank;
    const preparing = !mine && t && t.question_set.status === "preparing";
    const bankList = st.bank.map((q) => ({ ...q, difficulty: "medium", followup: { mode: "adaptive", count: 1, planned: [] } }));
    const list = (fromBank ? bankList : mine ? mineAll : st.questions || []).slice(0, n);
    const short = mine ? 0 : n - list.length;
    const mins = Math.round(list.reduce((a, q) => a + (EST[q.difficulty] || 3) + fuExpected(q.followup) * 2, 0) + short * 3);
    const resumes = S.resumes || [];
    const resumeSel = S.resumeSel !== undefined ? resumes.find((r) => r.id === S.resumeSel) || null
      : resumes.find((r) => r.id === t?.resume?.id) || resumes.find((r) => r.is_primary) || null;
    const act = S.me?.active_interview;
    const live = st.voice === "live";
    // 免費會員的 Live 有長度上限（8 分鐘）：選了更長的就提示，並自動展開設定讓使用者看到
    const liveLim = S.me?.usage?.live_max_minutes;
    const liveCap = live && liveLim != null && MODES[st.mode].min > liveLim;
    if (liveCap) st.more = true;

    const jobRow = h("div", { class: "su-row" }, h("span", { class: "k" }, "職缺"), h("div", { class: "v" }, has
      ? h("button", { class: "picker", type: "button", onclick: (e) => openMenu(e.currentTarget, [
        { title: "我的職缺" },
        ...tg.map((x) => ({ label: x.job.company_name, sub: `${x.job.title}・${x.question_set.status === "preparing" ? "出題中" : `${x.question_set.item_count} 題`}`, v: x.id, checked: x.id === t.id })),
        { sep: true }, ...addTargetMenuItems()], async (v) => {
        if (v === "jd" || v === "jobs") return onAddTargetPick(v);
        pickTarget(v); S.resumeSel = undefined; st.questions = null; draw(); await loadQuestions(); draw(); schedulePoll();
      }) }, h("b", null, t.job.company_name), h("span", null, t.job.title), icon("chev"))
      : [h("button", { class: "btn pri sm", type: "button", onclick: () => openJd() }, icon("plus"), "貼上職缺內容"),
        feature("job_search") ? h("a", { class: "linkb", href: "#jobs" }, "或從職缺庫挑選") : null]));

    const resumeRow = h("div", { class: "su-row" }, h("span", { class: "k" }, "履歷"), h("div", { class: "v" }, resumes.length
      ? h("button", { class: "picker", type: "button", onclick: (e) => openMenu(e.currentTarget, [
        { title: "使用的履歷" },
        ...resumes.map((r) => ({ label: r.filename, sub: r.parse_status === "parsed" ? null : "解析中", v: r.id, checked: resumeSel?.id === r.id })),
        { label: "不使用履歷", sub: "題目只依職缺出", v: "_none", checked: !resumeSel },
        { sep: true }, { icon: "upload", label: "上傳新履歷", v: "_up" }], (v) => {
        if (v === "_up") openSettings("resume", { onChanged: refresh });
        else { S.resumeSel = v === "_none" ? null : v; draw(); }
      }) }, icon("file"), h("b", null, resumeSel ? resumeSel.filename : "不使用履歷"), icon("chev"))
      : [h("button", { class: "btn out sm", type: "button", onclick: () => openSettings("resume", { onChanged: refresh }) }, icon("upload"), "上傳履歷"),
        h("span", { class: "hint" }, "建議上傳：Ava 會針對你履歷上的專案問細節，評分和建議也會更準")]));
    // 新手引導：還沒有職缺或履歷時，標出「貼職缺 → 上傳履歷 → 開始練習」走到哪一步
    const stepsDone = [has, resumes.length > 0, false];
    const cur = stepsDone.indexOf(false);
    const steps = !has || !resumes.length ? h("ol", { class: "steps", "aria-label": "開始前的步驟" },
      ["貼上職缺", "上傳履歷（建議）", "開始練習"].map((label, i) => h("li", { class: stepsDone[i] ? "done" : i === cur ? "cur" : "",
        "aria-current": i === cur ? "step" : null }, h("span", { class: "n", "aria-hidden": "true" }, stepsDone[i] ? icon("check", 12) : String(i + 1)), label))) : null;

    const preview = h("div", { class: "qprev" },
      h("div", { class: "qprev-h" }, h("span", null, mine ? (live ? `Ava 會照順序問你的題目（${list.length} 題）` : `你的題目（${list.length} 題）`)
        : live ? `Ava 會從這些主題聊起（${n} 個，不一定照順序）` : `本次題目（${n} 題）`),
        h("a", { href: `#questions/${t?.id}` }, "編輯題庫", icon("right", 14))),
      preparing || (st.questions === null && !fromBank)
        ? [...skel(2, "height:20px;margin:10px 0"), h("div", { class: "faint" }, "Ava 正在依職缺和履歷出題⋯")]
        : h("ol", null, list.map((q, i) => {
          const f = q.followup;
          const ft = live ? "" : f.mode === "fixed" ? `＋追問 ${f.count}` : f.mode === "planned" ? `＋追問 ${f.planned.length}` : f.mode === "adaptive" ? "＋可能追問" : "";
          return h("li", null, h("span", { class: "n" }, i + 1), h("span", null, q.text), h("span", { class: "c" }, `${q.category}${ft ? `・${ft}` : ""}`));
        }), short > 0 ? h("li", { class: "auto" }, h("span", { class: "n" }, list.length + 1), h("span", null, `還差 ${short} 題，開始時 Ava 會自動補上`)) : null));

    // 方式、長度、風格、語言平常收成一行摘要（多數人用預設就好），開始按鈕才不會被擠到畫面外
    const summary = [fromBank ? "只練常用題目" : mine ? "只練我的題目" : null, VOICE_MODES[st.voice].name,
      live ? `${MODES[st.mode].name} ${MODES[st.mode].min} 分鐘` : `${MODES[st.mode].name} ${list.length + short} 題（約 ${mins} 分鐘）`,
      PERSONAS[st.persona].name, LANGS[st.lang] === "English" ? "英文" : LANGS[st.lang]].filter(Boolean).join("・");
    const summaryRow = h("div", { class: "su-row" }, h("span", { class: "k" }, "設定"), h("div", { class: "v" },
      h("span", null, summary),
      h("button", { class: "linkb su-more", type: "button", "aria-expanded": String(!!st.more), "aria-controls": "suOpts",
        onclick: () => { st.more = !st.more; draw(); } }, st.more ? "收合" : "更改", icon("chev", 14))));
    const optionRows = h("div", { id: "suOpts" }, [
      h("div", { class: "su-row" }, h("span", { class: "k" }, "題目"), h("div", { class: "v" },
        seg([["all", "題庫"], ["mine", `只練我的題目 ${mineAll.length}`], ["bank", `常用題目 ${st.bank.length}`]], st.src, (v) => {
          if (v === "mine" && !mineAll.length) { toast("先到題庫新增你自己準備的題目"); return; }
          if (v === "bank" && !st.bank.length) { toast("先到側欄的「常用題目」新增題目"); location.hash = "#bank"; return; }
          st.src = v; draw();
        }, "題目來源"),
        h("span", { class: "hint" }, fromBank
          ? `照常用題目的順序問前 ${list.length} 題；開始時這些題目也會加到這個職缺的題庫`
          : mine
          ? (live ? "Ava 會照你寫的題目、照順序問，再依回答追問" : `照順序問你的前 ${list.length} 題，不會補 Ava 出的題目`)
          : mineAll.length ? "照題庫順序問；你加的題目排在最前面" : "Ava 出的題目；也可以到題庫加入你自己準備的題目"))),
      h("div", { class: "su-row" }, h("span", { class: "k" }, "方式"), h("div", { class: "v" },
        seg(Object.entries(VOICE_MODES).map(([k, m]) => [k, m.name]), st.voice, (v) => { st.voice = v; draw(); }, "面試方式"),
        h("span", { class: "hint" }, VOICE_MODES[st.voice].sub))),
      h("div", { class: "su-row" }, h("span", { class: "k" }, "長度"), h("div", { class: "v" },
        seg(Object.entries(MODES).map(([k, m]) => [k, live ? `${m.name} ${m.min} 分` : `${m.name} ${m.n}`]), st.mode, (v) => { st.mode = v; draw(); }, "面試長度"),
        h("span", { class: "hint" }, liveCap ? `免費會員 Live 對談最長 ${liveLim} 分鐘，請選「快速」，或購買點數成為付費會員`
          : live ? `約 ${MODES[st.mode].min} 分鐘，時間到 Ava 會收尾` : `約 ${mins} 分鐘（含追問）`))),
      h("div", { class: "su-row" }, h("span", { class: "k" }, "風格"), h("div", { class: "v" },
        seg(Object.entries(PERSONAS).map(([k, x]) => [k, x.name.slice(0, 2)]), st.persona, (v) => { st.persona = v; draw(); }, "面試官風格"),
        h("span", { class: "hint" }, PERSONAS[st.persona].sub))),
      h("div", { class: "su-row" }, h("span", { class: "k" }, "語言"), h("div", { class: "v" },
        seg(Object.entries(LANGS).map(([k, v]) => [k, v === "English" ? "英文" : v]), st.lang, (v) => { st.lang = v; draw(); }, "面試語言")))]);

    // 訪客：按鈕不反灰（反灰又沒說明會以為壞了），按了直接跳登入框
    const go = S.guest
      ? h("button", { class: "btn pri xl", type: "button", onclick: () => requireLogin("登入後貼上職缺、上傳履歷，就能開始跟 Ava 練習面試。") },
        icon("mic"), "登入後開始練習")
      : h("button", { class: "btn pri xl", type: "button", disabled: !has || preparing || st.busy, onclick: () => start(t, resumeSel) },
        icon("mic"), st.busy ? "準備中⋯" : live ? "開始 Live 面試" : "開始面試");

    replace(root,
      act ? h("div", { class: "banner" }, h("span", { class: "live-dot" }),
        h("span", { class: "t" }, h("b", null, act.status === "paused" ? "你有一場暫停中的面試" : "你有一場進行中的面試"),
          h("span", { class: "faint", style: "display:block" }, act.voice_mode === "live" ? `${act.company_name}・Live 對談`
            : `${act.company_name}・已回答 ${act.answered} 題，停在第 ${act.current_main_no} 題`)),
        h("button", { class: "btn out sm", type: "button", onclick: () => endActive(act) }, "結束並產生報告"),
        h("a", { class: "btn pri sm", href: `#chat/${act.id}` }, "繼續面試")) : null,
      h("h1", { class: "hello" }, has ? "準備好就開始" : "先告訴 Ava 你想應徵哪個職缺"),
      h("p", null, !has ? "貼上職缺內容，Ava 會依職缺和你的履歷出題，一分鐘內就能開始練習。"
        : live ? "Ava 會先讀過你的履歷和職缺，像真人面試官一樣跟你自由對談、即時追問。" : "Ava 會依你的履歷和職缺，一題一題用語音問你。"),
      steps,
      h("div", { class: "setup" }, jobRow, resumeRow, has ? [summaryRow, st.more ? optionRows : null] : null),
      h("div", { class: "start" }, go, has && !S.guest ? costLine(st, live) : null,
        h("div", { class: "faint" }, has ? [h("button", { class: "linkb", type: "button", onclick: () => openJd() }, icon("plus"), "貼上新職缺"), h("span", null, "・")] : null,
          h("span", null, live ? "開始前會請你允許使用麥克風，對談內容會轉成文字存檔，用來逐題評分"
            : "開始前會請你允許使用麥克風，每題回答都會錄音存檔"))),
      has ? h("div", { class: "setup" }, preview) : null);
  }

  async function start(t, resumeSel) {
    if (S.me?.active_interview) return askReplace(S.me.active_interview, () => start(t, resumeSel));
    st.busy = true;
    draw();
    const stream = await requestMic();
    if (!stream) { st.busy = false; draw(); return; }
    stream.getTracks().forEach((x) => x.stop());     // 面試頁會重新取得；這裡只確認權限
    try {
      const body = { target_id: t.id, length_mode: st.mode, persona: st.persona, language: st.lang, voice_mode: st.voice, recording_consent: true,
        question_source: st.src };
      if (S.resumeSel !== undefined) body.resume_id = resumeSel ? resumeSel.id : null;
      const r = await post("/interviews", body);
      await loadMe();
      location.hash = `#chat/${r.session.id}`;
    } catch (e) {
      st.busy = false;
      if (e.code === "ACTIVE_SESSION_EXISTS") { await loadMe(); draw(); return askReplace(S.me.active_interview, () => start(t, resumeSel)); }
      if (e.code === "SERVICE_BUSY") { toast(`目前人數較多，約 ${e.retryAfter || 30} 秒後再試`); draw(); return; }
      if (e.code === "INSUFFICIENT_CREDITS") {
        // 先記下目前的設定：儲值完回來時還原；也可以直接改用點數夠的面試
        try { sessionStorage.setItem(SETUP_KEY, JSON.stringify({ mode: st.mode, persona: st.persona, lang: st.lang, voice: st.voice, src: st.src })); } catch { /* 無痕模式 */ }
        rememberReturn();
        draw();
        insufficientDialog(e.details, { onAlt: (a) => { try { sessionStorage.removeItem(SETUP_KEY); } catch { /* ignore */ } st.mode = a.length_mode; st.voice = a.voice_mode; draw(); toast(`已改成${a.label}，確認後按「開始」`); } });
        return;
      }
      errorToast(e);
      draw();
    }
  }

  async function askReplace(act, then) {
    const ok = await confirmBox({ title: "你有一場暫停中的面試",
      text: act.voice_mode === "live" ? `${act.company_name} 的 Live 對談還沒結束。一次只能進行一場面試，要先把它結束嗎？已經聊過的內容會產生報告。`
        : `${act.company_name} 停在第 ${act.current_main_no} 題。一次只能進行一場面試，要先把它結束嗎？${act.answered ? `已回答的 ${act.answered} 題會產生報告。` : ""}`,
      ok: "結束它，開始新的", cancel: "回到那場面試" });
    if (!ok) { location.hash = `#chat/${act.id}`; return; }
    try { await post(`/interviews/${act.id}/end`, { reason: "user_ended" }); await loadMe(); renderSide(); then(); } catch (e) { errorToast(e); }
  }

  async function endActive(act) {
    const liveAct = act.voice_mode === "live";
    const ok = await confirmBox({ title: "結束這場面試？",
      text: liveAct ? "Ava 會把已經聊過的內容整理成逐題評分；還沒開始對談就不會產生報告。"
        : act.answered ? `已回答的 ${act.answered} 題會產生報告，還沒回答的題目不會評分。` : "你還沒有回答任何題目，結束後不會產生報告。",
      ok: liveAct || act.answered ? "結束並產生報告" : "結束面試", cancel: "先不要" });
    if (!ok) return;
    try {
      const r = await post(`/interviews/${act.id}/end`, { reason: "user_ended" });
      await loadMe();
      renderSide();
      if (r.report) { location.hash = `#report/${act.id}`; toast("面試已結束，Ava 正在評分"); } else { toast("面試已結束，沒有回答的題目不會產生報告"); draw(); }
    } catch (e) { errorToast(e); }
  }

  async function refresh() {
    await Promise.all([loadResumes(), loadTargets(), loadMe(), loadBank()]);
    if (ctx.isCurrent()) draw();
  }

  draw();
  tourWelcome();          // 第一次使用：帶看整個網站
  await Promise.all([loadQuestions(), loadBank()]);
  if (!ctx.isCurrent()) return;
  draw();
  schedulePoll();
  return () => clearTimeout(poll);
}
