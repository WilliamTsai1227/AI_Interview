// GPT-Live 連線：WebRTC（麥克風上行、Ava 語音下行）＋ data channel "oai-events"。
// SDP 交換交給後端代理（API 金鑰不給前端）；雙方字幕依「誰在說話」整理成一段一段的發言，交給呼叫端存檔。
// 事件名稱見 OpenAI Live 文件：session.started / *_transcript.delta / response.event / session.closed。
import { uuid } from "../api.js";
import { SpeechGuard } from "./guard.js";

const CLOSE_WAIT_MS = 5000;
const ICE_WAIT_MS = 3000;
// 連線狀態變成 disconnected 常常只是網路抖一下（Wi-Fi 切換、訊號差），瀏覽器幾秒內會自己恢復；
// 等這麼久還沒恢復才算斷線。failed 是瀏覽器確定連不回來，直接算斷線
const DISCONNECT_GRACE_MS = 6000;
const STATS_WAIT_MS = 800;
const TICK_MS = 1000;
const SLEEP_GAP_MS = 5000;       // 計時器隔這麼久才跑到：電腦休眠或分頁被瀏覽器凍結

export class LiveCall {
  /**
   * @param {MediaStream} stream 麥克風
   * @param {object} hooks onState(state) / onAudio(stream) / onDelta(turn) / onTurn(turn) / onTool(name, args) / onClosed(info) / onEvent(ev)
   *   / onOffTask(kind) Ava 被帶離題："stop"（在數數或重複，聲音已先關掉）、"long"（一次說太長）
   *   turn = { seq, role: "interviewer"|"candidate", text, started_ms, ended_ms }
   */
  constructor(stream, hooks = {}, nextSeq = 0) {
    this.stream = stream;
    this.hooks = hooks;
    this.seq = nextSeq;
    this.cur = null;
    this.pc = null;
    this.dc = null;
    this.audio = null;
    this.closed = null;          // session.closed 的 Promise
    this.muted = false;
    this.guard = new SpeechGuard();
    // 斷線診斷（rtc_lost 的內容）：以後使用者反映斷線，用來分辨是使用者網路、電腦休眠，還是 OpenAI 那邊
    this.closing = false;        // 我們自己要關（結束、重連）：之後的狀態變化不算斷線
    this.lost = false;
    this.graceTimer = null;
    this.startedAt = Date.now();
    this.connectedAt = null;     // WebRTC 連上的時間
    this.lastServerMsgAt = null; // 最後一次收到 OpenAI 的事件
    this.history = [];           // 最近幾次狀態變化 [{ s: "pc:disconnected", t: 相對開始的毫秒 }]
    this.hiddenAt = null;        // 分頁切到背景的時間
    this.lastGap = null;         // 最近一次計時器延遲（休眠、凍結）{ ms, at }
  }

  note(s) {
    this.history.push({ s, t: Date.now() - this.startedAt });
    if (this.history.length > 8) this.history.shift();
  }

  /** 判定斷線：只觸發一次；先收集診斷資料（最多等 STATS_WAIT_MS 拿連線統計）再通知呼叫端。 */
  async markLost(cause) {
    if (this.lost || this.closing) return;
    this.lost = true;
    clearTimeout(this.graceTimer);
    const info = { cause, ...this.diag() };
    const stats = await Promise.race([this.stats(), new Promise((r) => setTimeout(() => r(null), STATS_WAIT_MS))]).catch(() => null);
    if (stats) info.stats = stats;
    if (!this.closing) this.hooks.onState?.("lost", info);
  }

  /** 當下的連線與環境狀態（同步，不會失敗）。 */
  diag() {
    const now = Date.now();
    const pc = this.pc;
    const c = navigator.connection;
    return {
      pc: pc?.connectionState ?? null,
      ice: pc?.iceConnectionState ?? null,
      dc: this.dc?.readyState ?? null,
      online: navigator.onLine,                                  // false：瀏覽器自己知道沒網路
      net: c ? { type: c.type ?? null, eff: c.effectiveType ?? null, rtt: c.rtt ?? null, down: c.downlink ?? null } : null,
      visible: document.visibilityState,
      hidden_ms: this.hiddenAt ? now - this.hiddenAt : null,     // 在背景多久了
      connected_sec: this.connectedAt ? Math.round((now - this.connectedAt) / 1000) : null,
      server_quiet_ms: this.lastServerMsgAt ? now - this.lastServerMsgAt : null,   // 多久沒收到 OpenAI 的事件
      gap: this.lastGap ? { ms: this.lastGap.ms, ago_ms: now - this.lastGap.at } : null,   // 最近一次休眠／凍結
      history: this.history,
    };
  }

  /** 連線統計：實際使用的連線路徑（直連 host／經 NAT srflx／中繼 relay）、來回延遲、封包遺失。 */
  async stats() {
    if (!this.pc) return null;
    const rep = await this.pc.getStats();
    let pair = null;
    const byId = new Map();
    rep.forEach((r) => {
      byId.set(r.id, r);
      if (r.type === "candidate-pair" && (r.nominated || r.selected) && (!pair || r.state === "succeeded")) pair = r;
    });
    let inbound = null;
    rep.forEach((r) => { if (r.type === "inbound-rtp" && r.kind === "audio") inbound = r; });
    const local = pair && byId.get(pair.localCandidateId);
    return {
      pair_state: pair?.state ?? null,
      rtt_ms: pair?.currentRoundTripTime != null ? Math.round(pair.currentRoundTripTime * 1000) : null,
      local: local ? { type: local.candidateType, proto: local.protocol, net: local.networkType ?? null } : null,
      lost_packets: inbound?.packetsLost ?? null,
      jitter_ms: inbound?.jitter != null ? Math.round(inbound.jitter * 1000) : null,
    };
  }

  async connect(exchange) {
    const pc = new RTCPeerConnection();
    this.pc = pc;
    this.audio = new Audio();
    this.audio.autoplay = true;
    pc.addEventListener("track", (e) => {
      const remote = new MediaStream([e.track]);
      this.audio.srcObject = remote;
      this.audio.play().catch(() => {});
      this.hooks.onAudio?.(remote);       // 給 Ava 的人像對嘴型
    });
    pc.addEventListener("connectionstatechange", () => {
      const st = pc.connectionState;
      this.note(`pc:${st}`);
      if (st === "connected") {
        if (!this.connectedAt) this.connectedAt = Date.now();
        if (this.graceTimer) {             // 網路抖一下又自己恢復：通話不中斷，只留紀錄
          clearTimeout(this.graceTimer);
          this.graceTimer = null;
          this.hooks.onEvent?.({ type: "rtc_recovered", after_ms: Date.now() - this.disconnectedAt, ...this.diag() });
        }
      } else if (st === "disconnected") {
        if (this.closing || this.lost || this.graceTimer) return;
        this.disconnectedAt = Date.now();
        this.graceTimer = setTimeout(() => { this.graceTimer = null; this.markLost("disconnected_timeout"); }, DISCONNECT_GRACE_MS);
      } else if (st === "failed") {
        this.markLost("failed");
      }
    });
    pc.addEventListener("iceconnectionstatechange", () => this.note(`ice:${pc.iceConnectionState}`));
    // 分頁切到背景、電腦休眠：斷線時用來判斷是不是使用者這邊的原因
    this.onVis = () => { this.hiddenAt = document.visibilityState === "hidden" ? Date.now() : null; this.note(`vis:${document.visibilityState}`); };
    this.onNet = () => this.note(navigator.onLine ? "net:online" : "net:offline");
    document.addEventListener("visibilitychange", this.onVis);
    addEventListener("online", this.onNet);
    addEventListener("offline", this.onNet);
    let last = Date.now();
    this.ticker = setInterval(() => {
      const now = Date.now();
      if (now - last > SLEEP_GAP_MS) { this.lastGap = { ms: now - last - TICK_MS, at: now }; this.note(`gap:${Math.round((now - last) / 1000)}s`); }
      last = now;
    }, TICK_MS);
    this.stream.getAudioTracks().forEach((t) => { t.enabled = true; pc.addTrack(t, this.stream); });
    const dc = pc.createDataChannel("oai-events");          // 要在 createOffer 之前建立
    this.dc = dc;
    let resolveClosed;
    this.closed = new Promise((r) => { resolveClosed = r; });
    dc.addEventListener("message", ({ data }) => {
      let ev;
      try { ev = JSON.parse(data); } catch { return; }
      this.lastServerMsgAt = Date.now();
      this.handle(ev, resolveClosed);
    });
    dc.addEventListener("close", () => {
      this.note("dc:closed");
      this.flush();
      resolveClosed({ reason: "channel_closed", seconds: null });
    });
    await pc.setLocalDescription(await pc.createOffer());
    await waitIce(pc);
    const answer = await exchange(pc.localDescription.sdp);
    await pc.setRemoteDescription({ type: "answer", sdp: answer });
    this.hooks.onState?.("connecting");
  }

  handle(ev, resolveClosed) {
    switch (ev.type) {
      case "session.started":
      case "session.resumed":
        this.hooks.onState?.("live"); break;
      case "session.input_transcript.delta":
        this.append("candidate", ev); break;
      case "session.output_transcript.delta":
        this.append("interviewer", ev); break;
      case "session.delegation.created":
        // 沒有設定委派模型（client 模式）：面試不需要外部工具，請它直接繼續
        if (ev.delegation?.target === "client") {
          this.send({ type: "session.commentary.append", delegation_id: ev.delegation.id, content: "這場面試沒有外部工具可用，請直接繼續面試。" });
        }
        break;
      case "response.event": {
        const inner = ev.event || {};
        const item = inner.item;
        if (inner.type === "response.output_item.done" && item?.type === "function_call") {
          let args = {};
          try { args = JSON.parse(item.arguments || "{}"); } catch { /* ignore */ }
          this.hooks.onTool?.(item.name, args);
          this.send({ type: "response.item.create", item: { type: "function_call_output", call_id: item.call_id, output: JSON.stringify({ ok: true }) } });
          this.send({ type: "response.create" });
        }
        break;
      }
      case "session.closed":
        this.flush();
        resolveClosed({ reason: ev.reason || "closed", seconds: ev.usage?.seconds ?? null });
        // 不是我們要關的：OpenAI 那邊主動結束了這個對談，記下原因
        if (!this.closing) this.hooks.onEvent?.({ type: "live_server_closed", reason: String(ev.reason || "").slice(0, 80), ...this.diag() });
        this.hooks.onClosed?.(ev);
        break;
      case "error":
        this.hooks.onEvent?.({ type: "live_error", code: ev.error?.code, message: String(ev.error?.message || "").slice(0, 200) });
        break;
      default:
    }
  }

  /** 字幕片段：換人說話就把上一段收尾。 */
  append(role, ev) {
    if (!ev.delta) return;
    if (this.cur && this.cur.role !== role) this.flush();
    if (!this.cur) this.cur = { seq: this.seq++, role, text: "", started_ms: ev.start_ms ?? null, ended_ms: null };
    this.cur.text += ev.delta;
    if (ev.end_ms != null) this.cur.ended_ms = ev.end_ms;
    this.hooks.onState?.(role === "interviewer" ? "ava" : "you");
    this.hooks.onDelta?.(this.cur);
    if (role === "interviewer") this.check(ev.delta);
  }

  /** 離題防護：數數或重複時先關掉 Ava 的聲音，說回正常的話再打開（通話不中斷）。 */
  check(delta) {
    const r = this.guard.push(delta);
    if (r === "stop") this.silence(true);
    else if (r === "resume") this.silence(false);
    if (r === "stop" || r === "long") this.hooks.onOffTask?.(r);
  }

  /** 關／開 Ava 的聲音：直接關遠端音軌，<audio> 和擬真人像都會跟著沒聲音。 */
  silence(on) { this.pc?.getReceivers().forEach((r) => { if (r.track?.kind === "audio") r.track.enabled = !on; }); }

  flush() {
    const t = this.cur;
    this.cur = null;
    if (this.guard.held) this.silence(false);
    this.guard.reset();
    if (t && t.text.trim()) this.hooks.onTurn?.({ ...t, text: t.text.trim() });
  }

  send(ev) {
    if (this.dc?.readyState === "open") this.dc.send(JSON.stringify({ event_id: uuid(), ...ev }));
  }

  /** 對談中補充給 Ava 的指示（例如時間快到了）。 */
  instruct(text) { this.send({ type: "session.instructions.append", delegation_id: null, content: text }); }

  mute(on) {
    this.muted = on;
    this.send({ type: on ? "session.input_audio.mute" : "session.input_audio.unmute" });
    this.stream.getAudioTracks().forEach((t) => { t.enabled = !on; });
  }

  /** 正常關閉：送 session.close，等 session.closed（拿到計費秒數），逾時就直接斷線。 */
  async close() {
    if (!this.pc) return { reason: "not_connected", seconds: null };
    this.closing = true;
    this.send({ type: "session.close" });
    const info = await Promise.race([this.closed, new Promise((r) => setTimeout(() => r({ reason: "timeout", seconds: null }), CLOSE_WAIT_MS))]);
    this.flush();
    this.teardown();
    return info;
  }

  teardown() {
    this.closing = true;
    clearTimeout(this.graceTimer);
    clearInterval(this.ticker);
    if (this.onVis) document.removeEventListener("visibilitychange", this.onVis);
    if (this.onNet) { removeEventListener("online", this.onNet); removeEventListener("offline", this.onNet); }
    try { this.dc?.close(); } catch { /* ignore */ }
    try { this.pc?.close(); } catch { /* ignore */ }
    if (this.audio) { this.audio.srcObject = null; this.audio = null; }
    this.pc = null;
    this.dc = null;
  }
}

function waitIce(pc) {
  if (pc.iceGatheringState === "complete") return Promise.resolve();
  return new Promise((resolve) => {
    const done = () => { pc.removeEventListener("icegatheringstatechange", check); resolve(); };
    const check = () => { if (pc.iceGatheringState === "complete") done(); };
    pc.addEventListener("icegatheringstatechange", check);
    setTimeout(done, ICE_WAIT_MS);
  });
}
