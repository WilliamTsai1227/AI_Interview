// Live 面試官的「離題防護」：候選人叫 Ava 倒數一萬秒、同一句話重複一百次時，GPT-Live 有機會照做。
// 對談指示（interviewer.py）已經要求拒絕；這裡是第二道：從 Ava 的字幕認出正在數數或重複，
// 由呼叫端先把聲音關掉並送出更正指示，等 Ava 說回正常的話再打開。
const RUN = 5;            // 連續幾個遞增或遞減 1 的數字算在數數（正常面試不會這樣說話）
const REPEAT = 6;         // 同一句話連續幾次算在重複
const LONG = 600;         // 一次發言超過這麼多字（英文算兩倍長）就提醒說短一點，不關聲音
const TAIL = 400;         // 只看最後這麼多字

const ZH = { 零: 0, 〇: 0, 一: 1, 二: 2, 兩: 2, 两: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9 };
const ZH_UNIT = { 十: 10, 百: 100, 千: 1000 };
const EN = Object.fromEntries(("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
  + "sixteen seventeen eighteen nineteen").split(" ").map((w, i) => [w, i]));
"twenty thirty forty fifty sixty seventy eighty ninety".split(" ").forEach((w, i) => { EN[w] = (i + 2) * 10; });

/** 中文數字 → 數字陣列；連著兩個沒有單位的數字（「十九八七六」）是一個一個唸，拆成多個。 */
function zhNumbers(s) {
  const out = [];
  let total = 0, part = 0, digit = 0, prev = "";
  for (const c of s) {
    if (c in ZH) {
      if (prev && prev in ZH && ZH[prev] !== 0) { out.push(total + part + digit); total = 0; part = 0; }
      digit = ZH[c];
    } else if (c in ZH_UNIT) { part += (digit || 1) * ZH_UNIT[c]; digit = 0; }
    else { total = (total + part + digit) * 10000; part = 0; digit = 0; }
    prev = c;
  }
  out.push(total + part + digit);
  return out;
}

/** 英文數字片語 → 數字陣列（"ninety nine" 是一個，"nine eight" 是兩個）。 */
function enNumbers(words) {
  const out = [];
  let total = 0, part = null, last = null;      // last：上一個字的值，用來判斷能不能接在一起
  const push = () => { if (part !== null || total) out.push(total + (part || 0)); total = 0; part = null; last = null; };
  for (const w of words) {
    if (w === "and") continue;
    if (w === "hundred") { part = (part || 1) * 100; last = 100; continue; }
    if (w === "thousand") { total = (part || 1) * 1000; part = null; last = 1000; continue; }
    const v = EN[w];
    const joins = last === null || last >= 100 || (last >= 20 && v > 0 && v < 10);
    if (!joins) push();
    part = (part || 0) + v;
    last = v;
  }
  push();
  return out;
}

const TOKEN = /\d+|[零〇一二兩两三四五六七八九十百千萬万]+|[a-z]+|[^\s\d\p{P}\p{S}]/giu;
const isEn = (w) => w in EN || ["hundred", "thousand", "and"].includes(w);
const FILLER = new Set(["秒", "second", "seconds"]);

/** 字幕 → 數字與 null（null＝中間有其他的字）。標點會隔開英文片語。 */
function numbers(text) {
  const out = [];
  for (const phrase of text.toLowerCase().replace(/(\d),(?=\d{3}(?!\d))/g, "$1").split(/[,.;:!?，。、；：！？…\n]+/)) {
    let en = [];
    const endEn = () => { if (en.length) out.push(...enNumbers(en)); en = []; };
    for (const tk of phrase.match(TOKEN) || []) {
      if (FILLER.has(tk)) continue;
      if (isEn(tk)) { if (tk !== "and" || en.length) en.push(tk); continue; }
      endEn();
      if (/^\d/.test(tk)) out.push(Number(tk));
      else if (/^[零〇一二兩两三四五六七八九十百千萬万]/.test(tk)) out.push(...zhNumbers(tk));
      else out.push(null);
    }
    endEn();
  }
  return out;
}

export function isCounting(text) {
  let run = 1, step = 0, prev = null;
  for (const n of numbers(text.slice(-TAIL))) {
    const d = n === null || prev === null ? 0 : n - prev;
    if (Math.abs(d) === 1) { run = d === step ? run + 1 : 2; step = d; } else { run = 1; step = 0; }
    if (run >= RUN) return true;
    prev = n;
  }
  return false;
}

export function isRepeating(text) {
  const parts = split(text.slice(-TAIL));
  for (let size = 1; size <= 6; size++) {          // 一句話可能被空白或標點切成好幾段
    let same = 0;
    for (let i = size; i < parts.length; i++) {
      same = parts[i] === parts[i - size] ? same + 1 : 0;
      if (same >= size * (REPEAT - 1)) return true;
    }
  }
  return false;
}

const split = (text) => text.toLowerCase().split(/[\s,.;:!?，。、；：！？…]+/).filter(Boolean);
const plain = (text) => numbers(text).filter((n) => n === null).length;

/** 逐段餵 Ava 的字幕；回傳 "stop"（關聲音＋更正）、"long"（只提醒）、"resume"（說回正常的話了）或 null。 */
export class SpeechGuard {
  constructor() { this.reset(); }

  /** 換候選人說話：重新開始。 */
  reset() { this.seen = ""; this.held = null; this.warned = false; this.total = 0; }

  push(delta) {
    this.seen = (this.seen + delta).slice(-TAIL * 2);
    this.total += delta.length * (/[a-z]/i.test(delta) ? 0.5 : 1);
    if (isCounting(this.seen) || isRepeating(this.seen)) {
      this.held = split(this.seen);  // 記住剛才在重複什麼
      this.seen = "";                // 之後只看新的內容：繼續數就會再觸發一次
      return "stop";
    }
    if (this.held) {
      // 出現夠多「沒說過的話」才算回到面試
      const parts = split(this.seen);
      const fresh = parts.filter((p) => !this.held.some((x) => x.startsWith(p)));
      if (!fresh.length || fresh.at(-1) !== parts.at(-1) || plain(fresh.join(" ")) < 4) return null;
      this.held = null;
      this.seen = "";
      return "resume";
    }
    if (!this.warned && this.total > LONG) { this.warned = true; return "long"; }
    return null;
  }
}
