// Live 即時對談（voice_mode = live）：面試官由 GPT-Live 即時說話，使用者直接開口回答、可以隨時打斷。
// 前端只負責：連線、顯示雙方字幕、把字幕一段一段存回後端、時間到提醒收尾。題目切分與評分在結束後由後端做。
import { api, get, post, sse } from "../api.js";
import { $, clear, dots, h, icon, replace } from "../dom.js";
import { coach } from "../components/coach.js";
import { LiveCall } from "../interview/live.js";
import { fullscreenBtn, stage } from "../interview/stage.js";
import { requestMic } from "../interview/recorder.js";
import { renderSide } from "../shell.js";
import { fmtClock, LANGS, loadMe, PERSONAS } from "../store.js";
import { closeModal, confirmBox, errorToast, openModal, setHead, toast } from "../ui.js";

const FLUSH_MS = 3000;
const OVERTIME_SEC = 30;       // 時間到之後最多再講這麼久就強制結束（以後端給的 overtime_sec 為準）
const CLOCK_JUMP_SEC = 90;     // 時鐘一次跳這麼多＝電腦睡眠過：後端可能已經暫停計時，改問後端
const END_DELAY_MS = 3500;     // 面試官呼叫 end_interview 後，等結語說完再斷線
// end_interview 沒收到時的保險：提醒收尾後雙方都安靜這麼久就自動結束（時間已到就等短一點，讓結語播完）
const WRAP_QUIET_MS = 15000;
const TIME_UP_QUIET_MS = 8000;

export async function render(view, sid, ctx) {
  const ui = stage(view, sid);
  const chatBox = ui.chatBox;
  const dock = $("#dock");
  const st = {
    s: null, local: "loading", note: "", stream: null, call: null, talking: null, clock: null, hb: null, flusher: null,
    pending: [], events: [], bubbles: new Map(), done: new Set(), wrapped: false, timeUp: false, tickAt: 0, retryAt: 0, ending: false, ended: false, left: false, lastTalk: 0,
    reportStop: null, reportReady: false,
  };
  const alive = () => ctx.isCurrent() && !st.left;
  const live = () => st.s?.live || {};
  const remaining = () => (live().time_limit_sec || 0) - (st.s?.elapsed_sec || 0);

  // ---------- 畫面 ----------
  const scrollEnd = ui.scrollEnd;
  const sys = (text) => { chatBox.append(h("div", { class: "sysm" }, text)); scrollEnd(); };

  function bubble(turn) {
    st.lastTalk = Date.now();
    let el = st.bubbles.get(turn.seq);
    if (!el) {
      const tx = h("div", { class: "tx" });
      el = turn.role === "interviewer" ? h("div", { class: "m-ai" }, h("div", { class: "lab" }, "面試官"), tx) : h("div", { class: "m-me" }, tx);
      el.tx = tx;
      st.bubbles.set(turn.seq, el);
      chatBox.append(el);
    }
    el.tx.textContent = turn.text;
    if (turn.role === "interviewer") { ui.setCaption(turn.text); ui.setQuestion("面試官", turn.text); }
    scrollEnd();
  }

  function clockText() {
    const r = remaining();
    return r >= 0 ? `剩 ${fmtClock(r)}` : `超時 ${fmtClock(-r)}`;
  }

  // 超時倒數：時間到之後顯示在人像上，數到 0 就強制結束
  const overtime = () => live().overtime_sec || OVERTIME_SEC;
  function drawOvertime() {
    const r = remaining();
    const on = st.s?.status === "in_progress" && live().time_limit_sec > 0 && r <= 0 && !st.ending;
    ui.setCountdown(on ? Math.max(0, overtime() + r) : null, overtime());
  }

  function head() {
    const s = st.s;
    const done = !s || ["completed", "aborted"].includes(s.status);
    setHead("chat", `${s?.job?.company_name || ""} Live 面試`, s && !done ? clockText() : null, [
      fullscreenBtn(),
      done ? null : h("button", { class: "hbtn", type: "button", onclick: () => pause() }, icon("pause"), h("span", { class: "hide-m" }, "暫停")),
      done ? null : h("button", { class: "hbtn line", type: "button", onclick: () => endInterview() }, "結束面試"),
    ]);
  }

  function drawDock() {
    if (!alive()) return;
    dock.hidden = false;
    const topics = live().topics || [];
    const frac = live().time_limit_sec ? Math.min(1, (st.s?.elapsed_sec || 0) / live().time_limit_sec) : 0;
    const finished = st.s?.status === "completed";
    // 有工具時依面試官標記的主題；沒有工具時依時間估算
    const prog = h("div", { class: "prog", title: "面試議程" }, topics.map((t, i) => h("i", {
      class: finished || st.done.has(t.id) || (!live().tools && i < Math.floor(frac * topics.length)) ? "d"
        : (!live().tools && i === Math.floor(frac * topics.length)) ? "c" : "" })));
    let left = null, mid = [], btn = null, tip = "直接開口回答就好，面試官會自然接話；想插話也可以直接說。";
    const L = st.local;
    if (L === "loading" || L === "preparing") { mid = [dots(), L === "preparing" ? "面試官正在讀你的履歷和職缺⋯" : "載入中⋯"]; tip = "面試官會先看過履歷與職缺，整理好要問的重點。"; }
    else if (L === "start" || L === "rejoin") {
      mid = [L === "start" ? "準備好就開始，面試官會先打招呼" : "對談中斷了，按下按鈕重新接上"];
      btn = h("button", { class: L === "start" ? "btn pri" : "btn pri sm", id: L === "start" ? "liveStart" : null, type: "button",
        onclick: () => (L === "start" ? begin() : connect()) }, icon("mic"), L === "start" ? "開始對談" : "繼續對談");
    } else if (L === "connecting") { mid = [dots(), "正在接通面試官⋯"]; }
    else if (L === "live") {
      left = h("button", { class: "btn ghost sm", type: "button", "aria-pressed": String(!!st.call?.muted), onclick: () => toggleMute() },
        icon("mic"), st.call?.muted ? "取消靜音" : "靜音");
      // 每次接通都是面試官先開口（開場招呼或接回時的提示），他開口前不要叫使用者先講
      const waiting = !st.avaSpoke && st.talking !== "you";
      mid = st.call?.muted ? ["已靜音，面試官聽不到你"]
        : st.talking === "ava" ? [dots(), "面試官正在說話⋯"]
          : waiting ? [dots(), st.waitLong ? "面試官還沒開口？可以先說聲「你好」" : "已接通，面試官會先開口，請稍等⋯"]
            : [h("span", { class: "recdot" }), st.talking === "you" ? "正在聽你說⋯" : "面試官在聽，直接開口回答"];
      if (waiting) tip = "等面試官說完第一個問題再回答；之後直接開口就好，想插話也可以直接說。";
    } else if (L === "lost") {
      mid = ["連線中斷了，剛才的對話都已保存"];
      btn = h("button", { class: "btn pri sm", type: "button", onclick: () => reconnect() }, "重新連線");
    } else if (L === "paused") { mid = ["已暫停・計時停止"]; btn = h("button", { class: "btn pri sm", type: "button", onclick: () => resume() }, "繼續"); tip = "暫停期間不計時；24 小時內都能回來繼續。"; }
    else if (L === "unavailable") {
      mid = [st.note || "暫時連不上 Live 對談"];
      btn = h("button", { class: "btn pri sm", type: "button", onclick: () => connect() }, "重試");
      tip = "可以稍後再試，或結束這場面試，改用「依題目」模式。";
    } else if (L === "ending") { mid = [dots(), "正在保存對話⋯"]; tip = "保存完成後面試官會把對話整理成逐題評分。"; }
    else if (L === "done") {
      const rid = st.s?.status === "completed" ? st.s.id : null;
      mid = [rid ? (st.reportReady ? "面試結束，報告完成了" : "面試結束，面試官正在整理與評分") : "面試結束"];
      btn = rid ? h("a", { class: "btn pri sm", href: `#report/${rid}` }, "查看報告") : h("a", { class: "btn pri sm", href: "#new" }, "回到開始面試");
      tip = "";
    } else if (L === "error") { mid = [st.note || "連線出了點問題"]; btn = h("button", { class: "btn pri sm", type: "button", onclick: () => sync() }, "重試"); }
    replace(dock, h("div", { class: "dock-in" }, topics.length ? prog : null,
      h("div", { class: "vbar" }, left, h("div", { class: "st" }, mid), btn),
      tip ? h("div", { class: "faint", style: "text-align:center;margin-top:8px;font-size:.75rem" }, tip) : null));
  }

  const setLocal = (L, note = "") => {
    if (L === "live" && st.local !== "live") st.lastTalk = Date.now();     // 剛接通（含暫停後回來）重新計算安靜時間
    st.local = L; st.note = note;
    if (L !== "live") ui.setState(["connecting", "preparing", "ending"].includes(L) ? "thinking" : "idle");
    else if (!st.talking) ui.setState(st.avaSpoke ? "listening" : "thinking");
    drawOvertime();
    drawDock();
    syncCoach();
  };

  // 面試官準備好、等使用者按「開始對談」：打亮按鈕並跳出提示（按了、關掉提示、或狀態改變就收起來）
  function syncCoach() {
    const want = st.local === "start" && !st.coachOff && alive();
    if (want && !st.coachStop) {
      st.coachStop = coach(() => document.getElementById("liveStart"), {
        title: "面試官準備好了",
        body: "按「開始對談」，面試官會先跟你打招呼，之後直接開口回答就好。",
        onClose: () => { st.coachOff = true; st.coachStop = null; },
      });
    } else if (!want && st.coachStop) { st.coachStop(); st.coachStop = null; }
  }

  // ---------- 計時、心跳、存檔 ----------
  function startTimers() {
    clearInterval(st.clock); clearInterval(st.hb); clearInterval(st.flusher);
    st.tickAt = Date.now();
    st.clock = setInterval(() => {
      if (!st.s || st.s.status !== "in_progress") return;
      // 用實際經過的時間算：分頁在背景時瀏覽器會放慢計時器，只加 1 會愈走愈慢、時間到了也不會結束
      const passed = Math.floor((Date.now() - st.tickAt) / 1000);
      if (passed < 1) return;
      if (passed > CLOCK_JUMP_SEC) { resyncClock(); return; }
      st.tickAt += passed * 1000;
      const before = st.s.elapsed_sec;
      st.s.elapsed_sec += passed;
      const b = $("#hBadge");
      if (b) b.textContent = clockText();
      if (Math.floor(st.s.elapsed_sec / 15) !== Math.floor(before / 15)) drawDock();
      const r = remaining();
      drawOvertime();
      if (r <= -overtime()) {                                  // 倒數完：不管誰在說話都強制結束（失敗就隔幾秒再試）
        if (!st.ending && Date.now() >= st.retryAt) finish("completed");
        return;
      }
      if (r <= 0 && !st.timeUp && st.local === "live") {       // 時間到：請面試官立刻道別
        st.timeUp = st.wrapped = true;
        st.call?.instruct(live().time_up_cue);
        st.events.push({ type: "live_time_up", at: new Date().toISOString() });
        st.lastTalk = Date.now();
      } else if (!st.wrapped && st.local === "live" && r <= (live().wrap_up_sec || 90)) {
        st.wrapped = true;
        st.call.instruct(live().wrap_up_cue);
        st.events.push({ type: "live_wrap_up", at: new Date().toISOString() });
        st.lastTalk = Date.now();
      }
      const quiet = Date.now() - st.lastTalk;
      if (st.wrapped && st.local === "live" && !st.ending && (quiet >= WRAP_QUIET_MS || (r <= 0 && quiet >= TIME_UP_QUIET_MS))) {
        finish("completed");
      }
    }, 250);
    st.hb = setInterval(beat, (st.s?.limits?.heartbeat_sec || 15) * 1000);
    st.flusher = setInterval(() => flushTurns(), FLUSH_MS);
  }

  /** 電腦睡眠醒來：以後端的時間為準；後端已經因為沒有心跳而暫停時，走一般的回到面試流程。 */
  async function resyncClock() {
    st.tickAt = Date.now();
    let s;
    try { s = await get(`/interviews/${sid}`); } catch { return; }
    if (!alive() || st.ending) return;
    if (s.status !== "in_progress") { sync(); return; }
    st.s.elapsed_sec = s.elapsed_sec;
    st.tickAt = Date.now();
  }

  function stopTimers() { clearInterval(st.clock); clearInterval(st.hb); clearInterval(st.flusher); }

  /** 把累積的對話段落送回後端（失敗就留著下次再送；同一段重送不會重複）。 */
  async function flushTurns(usageSeconds = null, tries = 1) {
    if (!st.pending.length && !usageSeconds) return true;
    const turns = st.pending.splice(0, 100);
    for (let i = 0; i < tries; i++) {
      try {
        await post(`/interviews/${sid}/live/turns`, { turns, usage_seconds: usageSeconds });
        if (st.pending.length) return flushTurns(null, tries);
        return true;
      } catch (e) {
        if (e.code === "STATE_CONFLICT") return false;       // 面試已結束：不能再加
        if (e.code === "TRANSCRIPT_TOO_LONG") {               // 逐字稿到上限：不再重送，直接結束產生報告
          toast(e.message);
          if (alive() && !st.ending) setTimeout(() => alive() && finish("completed"), 0);
          return false;
        }
        await new Promise((r) => setTimeout(r, 600 * 2 ** i));
      }
    }
    st.pending.unshift(...turns);
    return false;
  }

  // ---------- 同步與連線 ----------
  async function sync() {
    try { st.s = await get(`/interviews/${sid}`); } catch (e) {
      if (e.status === 404) { toast("找不到這場面試"); location.hash = "#new"; return; }
      setLocal("error"); return;
    }
    if (!alive()) return;
    head();
    const s = st.s;
    if (s.status === "preparing") { setLocal("preparing"); setTimeout(() => alive() && sync(), 1500); return; }
    if (["completed", "aborted"].includes(s.status)) return finished();
    if (s.status === "in_progress" || s.status === "paused") ui.feedback.active(true);
    else ui.feedback.refresh();
    if (s.status === "ready") {
      sys(`${s.job.company_name}・${s.job.title}・Live 對談約 ${Math.round(live().time_limit_sec / 60)} 分鐘・${PERSONAS[s.persona].name}・${LANGS[s.language]}`);
      if (live().topics?.length) {
        sys(`面試官準備聊：${live().topics.map((t) => t.title).join("、")}`);
        ui.setQuestion("面試官準備聊的主題", live().topics.map((t) => t.title).join("、"));
      }
      return setLocal("start");
    }
    if (s.status === "paused") { sys("已回到面試・接著剛才的話題繼續"); return resume(); }
    sys("已回到面試・接著剛才的話題繼續");
    startTimers();
    return setLocal("rejoin");      // 重新整理後要使用者點一下才能播放聲音
  }

  async function ensureMic() {
    if (st.stream) return true;
    st.stream = await requestMic();
    return !!st.stream;
  }

  async function begin() {
    if (!(await ensureMic())) { setLocal("error", "需要麥克風權限才能開始"); return; }
    let r;
    try { r = await post(`/interviews/${sid}/start`, { expected_version: st.s.state_version }); } catch (e) {
      if (e.code === "STATE_CONFLICT") return sync();
      errorToast(e); return;
    }
    st.s = r.session;
    await loadMe(); renderSide();
    head(); startTimers();
    ui.feedback.active(true);
    return connect();
  }

  // 心跳：回報還在線上，順便送出累積的事件（斷線、時間到、工具呼叫⋯ 會存進 voice_events）
  function beat() {
    if (!st.s || st.s.status !== "in_progress") return;
    const events = st.events.splice(0);
    post(`/interviews/${sid}/heartbeat`, { phase: st.local, rtc_state: st.call?.pc?.connectionState || null, events })
      .catch(() => st.events.unshift(...events));
  }

  async function connect() {
    if (!(await ensureMic())) { setLocal("error", "需要麥克風權限才能開始"); return; }
    setLocal("connecting");
    if (st.s.avatar) await ui.startAvatar();       // 擬真人像先接上，面試官第一句話就能對嘴；連不上就用頭貼
    if (!alive()) return;
    const next = Math.max(live().next_seq || 0, st.call?.seq || 0);
    st.call?.teardown();
    clearTimeout(st.waitTimer); st.waitTimer = null; st.avaSpoke = false; st.waitLong = false; st.talking = null;
    const call = new LiveCall(st.stream, {
      onState: (x, info) => {
        if (call !== st.call || !alive()) return;
        // info：斷線原因與當下的網路／分頁／連線狀態（見 interview/live.js 的 diag），立刻送出，不等下一次心跳
        if (x === "lost") { st.events.push({ type: "rtc_lost", ...info, at: new Date().toISOString() }); beat(); flushTurns(); setLocal("lost"); return; }
        if (x === "ava" || x === "you") {
          if (x === "ava" && !st.avaSpoke) { st.avaSpoke = true; clearTimeout(st.waitTimer); }
          if (st.talking !== x) { st.talking = x; ui.setState(x === "ava" ? "speaking" : "listening"); if (x === "you") ui.setCaption(""); drawDock(); }
          return;
        }
        if (x === "live") {
          // 面試官遲遲沒開口（模型偶爾會等使用者先出聲），10 秒後改提示，讓使用者知道可以先打招呼
          if (!st.avaSpoke && !st.waitTimer) st.waitTimer = setTimeout(() => { if (call === st.call && alive() && !st.avaSpoke) { st.waitLong = true; drawDock(); } }, 10000);
          setLocal("live");
        }
      },
      onAudio: (stream) => ui.voice(stream, call.audio),
      onDelta: (t) => bubble(t),
      onTurn: (t) => { st.pending.push(t); bubble(t); },
      onTool: (name, args) => {
        st.events.push({ type: `tool_${name}`, args, at: new Date().toISOString() });
        if (name === "mark_topic_done" && args.topic_id) { st.done.add(args.topic_id); drawDock(); }
        if (name === "end_interview" && !st.ending) setTimeout(() => alive() && finish("completed"), END_DELAY_MS);
      },
      onOffTask: (kind) => {        // 面試官被叫去數數、重複同一句話，或一次說太長：請面試官回到面試
        call.instruct(kind === "stop" ? live().off_task_cue : live().too_long_cue);
        st.events.push({ type: `live_off_task_${kind}`, at: new Date().toISOString() });
      },
      onEvent: (ev) => st.events.push({ ...ev, at: new Date().toISOString() }),
    }, next);
    st.call = call;
    try {
      await call.connect(async (sdp) => {
        const r = await post(`/interviews/${sid}/live/connect`, { sdp });
        st.s.elapsed_sec = r.elapsed_sec;
        st.tickAt = Date.now();
        return r.sdp;
      });
      if (st.local === "connecting") setLocal("live");
    } catch (e) {
      call.teardown();
      if (!alive()) return;
      if (e.code === "LIVE_TIME_UP" || e.code === "LIVE_CONNECT_LIMIT") { toast(e.message); return finish("completed"); }
      // 連線太頻繁（每次連線之間至少隔幾秒）：等一下自動再連一次
      if (e.code === "RATE_LIMITED" && !st.connectRetried) {
        st.connectRetried = true;
        setLocal("connecting");
        await new Promise((r) => setTimeout(r, (e.retryAfter || 5) * 1000));
        st.connectRetried = false;
        return alive() ? connect() : undefined;
      }
      if (e.code === "STATE_CONFLICT") return sync();
      if (e.code === "LIVE_UNAVAILABLE") return setLocal("unavailable", e.message);
      setLocal("unavailable", e.message || "暫時連不上 Live 對談");
    }
  }

  async function reconnect() {
    st.call?.teardown();
    await flushTurns(null, 3);
    return connect();
  }

  function toggleMute() {
    if (!st.call) return;
    st.call.mute(!st.call.muted);
    drawDock();
  }

  // ---------- 暫停、結束 ----------
  async function hangUp() {
    const call = st.call;
    st.call = null;
    const info = call ? await call.close() : null;
    await flushTurns(info?.seconds || null, 3);
  }

  async function pause() {
    if (!st.s || st.s.status !== "in_progress" || st.ending) return;
    setLocal("ending");
    await hangUp();
    ui.stopAvatar();                                // 暫停時不佔用擬真人像（依分鐘計費）
    try {
      const r = await post(`/interviews/${sid}/pause`, { expected_version: st.s.state_version, reason: "user" });
      st.s = r.session;
    } catch (e) { if (e.code !== "STATE_CONFLICT") errorToast(e); }
    setLocal("paused");
    await loadMe();
    openModal({ cls: "sm", bodyStyle: "text-align:center;padding:32px 24px 26px", body: [
      h("h2", { style: "font-size:1.2rem;font-weight:600" }, "已暫停"),
      h("p", { class: "muted", style: "margin-top:8px" }, "計時已停止，剛才的對話都保存好了。24 小時內回來，面試官會接著剛才的話題繼續。"),
      h("div", { class: "row", style: "justify-content:center;margin-top:20px" },
        h("button", { class: "btn out", type: "button", onclick: () => { closeModal(); location.hash = "#new"; } }, "先離開"),
        h("button", { class: "btn pri", type: "button", onclick: () => { closeModal(); resume(); } }, "繼續面試")),
    ] });
  }

  async function resume() {
    try {
      const r = await post(`/interviews/${sid}/resume`, { expected_version: st.s.state_version });
      st.s = r.session;
    } catch (e) {
      if (e.code === "STATE_CONFLICT") return sync();
      errorToast(e); return;
    }
    await loadMe();
    head(); startTimers();
    return connect();
  }

  async function endInterview() {
    const talked = (live().turn_count || 0) + st.pending.length + st.bubbles.size > 0;
    const ok = await confirmBox({ title: "結束這場面試？",
      text: talked ? "面試官會把剛才的對話整理成一題一題，逐題評分並給改善建議。" : "還沒有開始對談，結束後不會產生報告。",
      ok: talked ? "結束並產生報告" : "結束面試", cancel: "繼續面試" });
    if (ok) finish("user_ended");
  }

  async function finish(reason) {
    if (st.ending) return;
    st.ending = true;
    drawOvertime();
    setLocal("ending");
    // 先切斷雙方的聲音，再等通話正常關閉（最多 5 秒）與存檔，不讓面試官在這段時間繼續說
    ui.stopAvatar();
    if (st.call?.audio) st.call.audio.muted = true;
    st.call?.mute(true);
    await hangUp();
    try {
      const r = await post(`/interviews/${sid}/end`, { expected_version: null, reason });
      st.s = r.session;
      st.ended = true;
    } catch (e) { st.ending = false; st.retryAt = Date.now() + 5000; errorToast(e); setLocal("error"); return; }
    await finished();
    // 剛在這裡結束（時間到或按結束）：直接帶去報告頁，報告頁會顯示評分進度、好了會通知。
    // 重新打開已經結束的面試不會走到這裡，可以留下來看對話紀錄
    if (!alive()) return;
    if (st.s.status === "completed") { location.hash = `#report/${sid}`; toast("面試結束，面試官正在整理報告"); }
    else { location.hash = "#new"; toast("面試已結束，這場沒有回答內容，不會產生報告"); }     // 沒聊到內容：不用再按「回到開始面試」
  }

  async function finished() {
    stopTimers();
    ui.stopAvatar();
    ui.feedback.active(st.s.status === "completed" && !st.reportReady);    // 切題後會換成正式評分，報告好之前持續更新
    ui.feedback.refresh();
    ui.setCaption("");
    ui.setQuestion("面試結束", st.s.status === "completed" ? "每題的分數與改善建議都在下面；完整報告評完就能查看。" : "這場沒有回答內容，不會產生報告。");
    head();
    await loadMe(); renderSide();
    if (st.s.status === "completed") reportCard();
    else sys("這場沒有對談內容，所以不會產生報告。");
    setLocal("done");
  }

  function reportCard() {
    const sub = h("span", { class: "faint" }, "面試官正在把對話整理成逐題評分，完成後會通知你");
    const tail = h("span", null, dots());
    chatBox.append(h("a", { class: "rcard", href: `#report/${sid}` }, h("span", { class: "ic" }, icon("report")),
      h("span", { style: "flex:1;min-width:0" }, h("b", null, `面試報告・${st.s.job.company_name}`), sub), tail));
    scrollEnd();
    const listen = () => {
      st.reportStop = sse(`/interviews/${sid}/report/events`, (ev, data) => {
        if (ev === "report_ready" || (ev === "snapshot" && data.status === "ready")) {
          st.reportReady = true;
          ui.feedback.active(false);
          ui.feedback.refresh();
          sub.textContent = `總分 ${data.overall_score ?? ""}・逐題評分與改善建議`;
          replace(tail, h("span", { style: "color:var(--ink-3)" }, icon("right", 18)));
          if (alive()) { toast("報告完成了"); drawDock(); }
        } else if (ev === "report_failed" || (ev === "snapshot" && data.status === "failed")) {
          st.reportReady = true;     // 不再重連；點進報告頁可以重新產生
          loadMe().catch(() => {});  // 失敗時已退點
          sub.textContent = "報告產生失敗，點進去可以重新產生（點數已退回）";
          replace(tail, h("span", { style: "color:var(--ink-3)" }, icon("right", 18)));
        }
      }, () => {
        if (!st.reportReady && alive()) setTimeout(() => { if (!st.reportReady && alive()) listen(); }, 3000);
      });
    };
    listen();
  }

  // ---------- 啟動 ----------
  head();
  drawDock();
  sync();

  // 關掉分頁：補送字幕並暫停（24 小時內可回來繼續）
  const onUnload = () => {
    if (st.s?.status !== "in_progress" || st.ended) return;
    st.call?.flush();
    if (st.pending.length) api(`/interviews/${sid}/live/turns`, { method: "POST", body: { turns: st.pending.splice(0, 100) }, keepalive: true }).catch(() => {});
    api(`/interviews/${sid}/pause`, { method: "POST", body: { reason: "page_leave" }, keepalive: true }).catch(() => {});
  };
  window.addEventListener("pagehide", onUnload);

  return async () => {
    st.left = true;
    st.coachStop?.(); clearTimeout(st.waitTimer);
    window.removeEventListener("pagehide", onUnload);
    stopTimers();
    st.reportStop?.();
    const leaving = st.s?.status === "in_progress" && !st.ended && !st.ending;
    if (leaving) await hangUp(); else st.call?.teardown();
    st.stream?.getTracks().forEach((t) => t.stop());
    ui.destroy();
    dock.hidden = true;
    clear(dock);
    if (leaving) {
      try { await post(`/interviews/${sid}/pause`, { reason: "page_leave" }); toast("面試已暫停，24 小時內都能回來繼續"); } catch { /* ignore */ }
    }
    await loadMe().catch(() => {});
  };
}
