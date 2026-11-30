// 產品介紹頁（/landing）：輸入框打字提示、捲動出現、送出後帶著職缺內容進 app（不用先登入，要用功能時才登入）。
// 內容都寫在 landing.html（讓搜尋引擎讀得到），這裡只處理互動，不使用 innerHTML。

const LANDING_JD_KEY = "landing-jd";   // main.js 進 app 後會讀這個 key，打開「貼上職缺內容」並預先填好
const EXAMPLES = [
  "資深後端工程師｜Python、FastAPI、PostgreSQL，負責支付系統的穩定性⋯",
  "產品經理｜B2B SaaS，帶 3 人小組提升新用戶 30 天留存⋯",
  "數據分析師｜熟悉 SQL 與 A/B 測試，和行銷團隊一起訂成長指標⋯",
  "UI/UX 設計師｜主導 App 改版，建立並維護設計系統⋯",
];
const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

// 導覽列：離開頂端後加上底色
const nav = document.getElementById("nav");
const onScroll = () => nav.classList.toggle("scrolled", scrollY > 8);
addEventListener("scroll", onScroll, { passive: true });
onScroll();

// 輸入框的 placeholder 像有人在打字一樣輪播範例；使用者開始輸入或聚焦就停
const ta = document.getElementById("jd");
if (!reduced) {
  let i = 0, n = 0, del = false, timer = 0;
  const tick = () => {
    if (document.activeElement === ta || ta.value) { ta.placeholder = "貼上職缺內容（職稱和工作內容就夠）"; timer = setTimeout(tick, 600); return; }
    const s = EXAMPLES[i];
    n += del ? -2 : 1;
    ta.placeholder = s.slice(0, Math.max(0, n));
    let wait = del ? 18 : 55;
    if (!del && n >= s.length) { del = true; wait = 1800; }
    else if (del && n <= 0) { del = false; i = (i + 1) % EXAMPLES.length; wait = 400; }
    timer = setTimeout(tick, wait);
  };
  timer = setTimeout(tick, 900);
  addEventListener("pagehide", () => clearTimeout(timer));
}

// 送出：有貼內容就暫存起來，進 app 後自動帶入（訪客按「加入」時才要登入）
const form = document.getElementById("prompt");
form.addEventListener("submit", (e) => {
  e.preventDefault();
  const text = ta.value.trim();
  if (text && text.length < 20) {
    form.classList.remove("shake");
    void form.offsetWidth;   // 重新觸發動畫
    form.classList.add("shake");
    ta.focus();
    return;
  }
  try { if (text) sessionStorage.setItem(LANDING_JD_KEY, text); } catch { /* 無痕模式：直接進 app */ }
  location.href = "/#new";
});
ta.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) form.requestSubmit();
});

// 捲動到畫面內才淡入
const targets = document.querySelectorAll(".reveal");
if (reduced || !("IntersectionObserver" in window)) targets.forEach((el) => el.classList.add("in"));
else {
  const io = new IntersectionObserver((entries) => {
    for (const en of entries) if (en.isIntersecting) { en.target.classList.add("in"); io.unobserve(en.target); }
  }, { threshold: 0.18, rootMargin: "0px 0px -40px 0px" });
  targets.forEach((el) => io.observe(el));
}
