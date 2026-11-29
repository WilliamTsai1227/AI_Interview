"""本機示範資料：可重複執行。不呼叫 OpenAI，也不改資料表。

建立固定的 demo 使用者（與 Demo 登入同一個 Email），並寫入行銷截圖用的完整流程：
一份已解析的虛構履歷、一份修改完成的履歷（含初篩檢查）、一個後端職缺
（職缺解讀、面試建議／能力落差、題庫）、一場已完成的模擬面試與報告、一份能力落差分析。

人名與公司都是虛構的。ENV 不是 dev 時拒絕執行。

    cd backend
    .venv/bin/python -m scripts.seed_demo
"""
import asyncio
import hashlib
import sys
import uuid

from app.ai.knowledge import resume_screening as rs
from app.core import db
from app.core.config import settings
from app.modules.auth.demo import DEMO_DISPLAY_NAME, DEMO_EMAIL, ensure_user
from app.modules.revisions.service import _doc_hash, final_lines

SEED_KEY = "demo-seed-v1"
JOB_REF = "harborline-backend-2026"
RESUME_FILENAME = "陳予安_後端履歷.pdf"
COMPANY = "澄灣科技"
TITLE = "後端工程師"


def _die(message: str) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(1)


def _search_text() -> str:
    return " ".join([TITLE, COMPANY, "Python", "FastAPI", "PostgreSQL", "Redis", "Docker", "Kubernetes"])


def _resume_body() -> tuple[str, dict, dict]:
    raw = """陳予安
後端工程師
yuan.chen@example.com

摘要
四年後端經驗，主要用 Python 寫 API。目前在北岸雲端負責倉儲客戶的出貨查詢，之前在楓橋數位做會員系統。

工作經歷
北岸雲端　後端工程師　2024/04 – 至今　台北
- 負責倉儲客戶的訂單查詢 API，用 FastAPI 與 PostgreSQL 維護日常出貨流程
- 把熱門查詢加上 Redis 快取，尖峰時段的錯誤率明顯下降

楓橋數位　後端工程師　2022/07 – 2024/03　新北
- 參與會員系統後端，使用 Python 撰寫內部管理 API
- 協助維護公司官網的 jQuery 表單

技能
Python、FastAPI、PostgreSQL、Redis、Docker、Git、Linux

學歷
岸灣大學 資訊工程學系　2018 – 2022
"""
    parsed = {
        "name": DEMO_DISPLAY_NAME,
        "summary": "四年後端經驗，主要用 Python 寫 API。目前在北岸雲端負責倉儲客戶的出貨查詢，之前在楓橋數位做會員系統。",
        "years_experience": 4,
        "experiences": [
            {"org": "北岸雲端", "title": "後端工程師", "start": "2024-04", "end": "",
             "bullets": ["負責倉儲客戶的訂單查詢 API，用 FastAPI 與 PostgreSQL 維護日常出貨流程",
                         "把熱門查詢加上 Redis 快取，尖峰時段的錯誤率明顯下降"]},
            {"org": "楓橋數位", "title": "後端工程師", "start": "2022-07", "end": "2024-03",
             "bullets": ["參與會員系統後端，使用 Python 撰寫內部管理 API",
                         "協助維護公司官網的 jQuery 表單"]},
        ],
        "education": ["岸灣大學 資訊工程學系"],
        "skills": ["Python", "FastAPI", "PostgreSQL", "Redis", "Docker", "Git", "Linux"],
        "projects": [{"name": "倉儲出貨查詢", "role": "後端", "impact": "整理訂單查詢路徑，尖峰時段比較穩定"}],
        "achievements": ["訂單查詢 API 在出貨尖峰時段的錯誤率下降"],
    }
    analysis = {
        "highlights": ["有寫出服務的對象（倉儲出貨）", "有提到 FastAPI、PostgreSQL、Redis"],
        "improvements": ["訂單查詢還沒有寫出改善前後的數字", "官網 jQuery 跟目前想投的後端職缺無關"],
    }
    return raw, parsed, analysis


def _job_copy() -> dict:
    raw = """澄灣科技　後端工程師（中級）
地點：台北市大安區　全職　混合辦公（每週兩天遠端）
月薪：70,000–95,000

關於
澄灣科技做港口倉儲的庫存與派車系統，給中小型物流倉庫用。這次要找的人會加入出貨平台小組，跟兩位後端一起維護現有 API，也會參與下一個倉儲據點的上線。

工作內容
- 用 Python／FastAPI 設計並維護出貨與庫存 API
- 整理 PostgreSQL 查詢與索引，讓尖峰出貨時延遲維持穩定
- 用 Redis 處理重複讀取與短時間的工作排程
- 把服務放進 Docker，並協助既有環境往 Kubernetes 靠攏
- 和前端、倉管窗口一起釐清出貨規則，補上測試

條件
- 兩年以上 Python 後端經驗，寫過會上線的 API
- 熟悉 PostgreSQL，能解釋索引為什麼有效
- 用過 Redis 或類似的快取
- 熟悉 Docker；有 Kubernetes 部署經驗加分
- 能把一次延遲或錯誤率的改善講清楚
"""
    return {
        "raw": raw,
        "about": "澄灣科技做港口倉儲的庫存與派車系統，給中小型物流倉庫用。出貨平台小組要再補一位後端，一起維護現有 API，也參與下一個倉儲據點上線。",
        "summary": "這個職缺是在維護已經上線的倉儲出貨 API，不是從零做一個新產品。日常會碰到 PostgreSQL 查詢、Redis，以及把服務收進容器。",
        "duties": [
            "用 Python／FastAPI 設計並維護出貨與庫存 API",
            "整理 PostgreSQL 查詢與索引，讓尖峰出貨時延遲穩定",
            "用 Redis 處理重複讀取與短時間的工作排程",
            "把服務放進 Docker，並協助既有環境往 Kubernetes 靠攏",
            "和前端、倉管窗口釐清出貨規則，補上測試",
        ],
        "requirements": [
            "兩年以上 Python 後端經驗，寫過會上線的 API",
            "熟悉 PostgreSQL，能解釋索引為什麼有效",
            "用過 Redis 或類似的快取",
            "熟悉 Docker；有 Kubernetes 部署經驗加分",
            "能把一次延遲或錯誤率的改善講清楚",
        ],
        "tags": ["Python", "FastAPI", "PostgreSQL", "Redis", "Docker", "Kubernetes"],
    }


def _revision_content() -> tuple[dict, list, dict, dict, dict]:
    setup = {"goal": "target", "language": "zh", "length": "one", "correction": "",
             "portfolio_links": [], "seed_key": SEED_KEY}
    cards = [
        {"kind": "quantify", "context": "北岸雲端的訂單查詢 API",
         "question": "你寫「負責訂單查詢 API」，速度大概改善了多少？",
         "options": [{"label": "有數字", "opens_detail": True}, {"label": "沒有量過", "opens_detail": False}],
         "detail_prompt": "寫下指標和前後數字", "example": "p95 從 800ms 降到 180ms"},
        {"kind": "gap", "context": "職缺希望有人碰過 Kubernetes",
         "question": "職缺把 Kubernetes 寫成加分，你的履歷沒提到。你做過嗎？",
         "options": [{"label": "有，我來補充", "opens_detail": True}, {"label": "還沒有實戰", "opens_detail": False}],
         "detail_prompt": "在哪裡用、負責什麼", "example": "用 Helm 部署過 API"},
        {"kind": "prune", "context": "楓橋數位的官網", "quote": "協助維護公司官網的 jQuery 表單",
         "question": "這條可能已經過時：協助維護公司官網的 jQuery 表單",
         "options": [{"label": "刪掉"}, {"label": "縮成一句"}, {"label": "保留"}]},
    ]
    answers = {
        "0": {"choice": "有數字", "text": "訂單查詢 API 的 p95 從 800 毫秒降到 180 毫秒，主要是補了 PostgreSQL 條件索引，並把重複查詢放進 Redis。", "skipped": False},
        "1": {"choice": "還沒有實戰", "text": "正式環境沒用過 Kubernetes。目前是 Docker Compose 在本機把 API、PostgreSQL 和 Redis 一起跑起來。", "skipped": False},
        "2": {"choice": "刪掉", "text": "", "skipped": False},
    }
    result = {
        "name": DEMO_DISPLAY_NAME,
        "headline": "後端工程師・約 4 年經驗",
        "contact": "yuan.chen@example.com",
        "summary": "補上訂單查詢的延遲數字，拿掉跟職缺無關的 jQuery 經歷。",
        "tips": ["職缺把 Kubernetes 寫成加分。你說還沒有實戰，所以履歷沒有寫成會，可以到能力落差分析排一個練習。"],
        "sections": [
            {"title": "摘要", "entries": [{"title": "", "meta": "", "lines": [
                {"id": "sum-1", "change": "edit", "card": 0,
                 "original": "四年後端經驗，主要用 Python 寫 API。目前在北岸雲端負責倉儲客戶的出貨查詢，之前在楓橋數位做會員系統。",
                 "text": "後端工程師，約四年經驗，用 Python／FastAPI 維護上線中的 API。最近在北岸雲端把倉儲訂單查詢的 p95 從 800 毫秒降到 180 毫秒。",
                 "reason": "你在第 1 題補上了延遲數字"},
            ]}]},
            {"title": "工作經歷", "entries": [
                {"title": "後端工程師｜北岸雲端", "meta": "2024/04 – 至今・台北", "lines": [
                    {"id": "exp1-1", "change": "edit", "card": 0,
                     "original": "負責倉儲客戶的訂單查詢 API，用 FastAPI 與 PostgreSQL 維護日常出貨流程",
                     "text": "負責倉儲客戶的訂單查詢 API（FastAPI、PostgreSQL），把 p95 從 800 毫秒降到 180 毫秒",
                     "reason": "補上你回答的前後數字"},
                    {"id": "exp1-2", "change": "keep", "card": -1, "original": "", "reason": "",
                     "text": "把熱門查詢加上 Redis 快取，尖峰時段的錯誤率明顯下降"},
                    {"id": "exp1-3", "change": "new", "card": 0, "original": "",
                     "text": "為出貨狀態查詢補上 PostgreSQL 條件索引，並說明為什麼這個條件用得上索引",
                     "reason": "來自你在第 1 題補充的做法"},
                ]},
                {"title": "後端工程師｜楓橋數位", "meta": "2022/07 – 2024/03・新北", "lines": [
                    {"id": "exp2-1", "change": "keep", "card": -1, "original": "", "reason": "",
                     "text": "參與會員系統後端，使用 Python 撰寫內部管理 API"},
                    {"id": "exp2-2", "change": "remove", "card": 2, "original": "",
                     "text": "協助維護公司官網的 jQuery 表單",
                     "reason": "你在第 3 題選了刪掉"},
                ]},
            ]},
            {"title": "技能", "entries": [{"title": "", "meta": "", "lines": [
                {"id": "sk-1", "change": "keep", "card": -1, "original": "", "reason": "",
                 "text": "Python、FastAPI、PostgreSQL、Redis、Docker、Git、Linux"},
            ]}]},
            {"title": "學歷", "entries": [{"title": "", "meta": "", "lines": [
                {"id": "ed-1", "change": "keep", "card": -1, "original": "", "reason": "",
                 "text": "岸灣大學 資訊工程學系"},
            ]}]},
        ],
    }
    final = final_lines(result, {})
    review = {
        "verdict": "pass",
        "verdict_reason": "成果有數字、職缺關鍵字大多對得上",
        "first_impression": "看得出是做過上線 API 的後端，第一條就有延遲數字",
        "score_before": 64,
        "score_after": 81,
        "strengths": ["訂單查詢寫出 p95 前後數字", "技能和職缺用詞對得上"],
        "issues": [
            {"perspective": "manager", "severity": "medium", "title": "還沒有 Kubernetes 實戰",
             "detail": "職缺把它寫成加分。履歷沒有寫成會是對的，面試要準備怎麼從 Docker Compose 接上去。",
             "line_id": None},
            {"perspective": "hr", "severity": "low", "title": "Redis 那條還沒有數字",
             "detail": "快取寫了錯誤率下降，但沒有寫下降多少。有數字可以補在同一條。",
             "line_id": "exp1-2"},
        ],
        "keywords": rs.keywords_present(
            ["Python", "FastAPI", "PostgreSQL", "Redis", "Docker", "Kubernetes"], rs.doc_text(final)),
        "doc_hash": _doc_hash(final),
        "prompt_version": "demo_seed",
    }
    return setup, cards, answers, result, review


def _insight() -> dict:
    return {
        "essence": "澄灣科技要的不是從零生一個新產品的人，而是能把已經在跑的倉儲出貨 API 顧好、讓尖峰出貨時查詢還穩得住的後端。Kubernetes 寫在後面，比較像加分，不是第一天就要你接手整個叢集。",
        "persona": [
            "寫過會上線的 Python API，講得出自己改了哪一條路徑",
            "碰過 PostgreSQL 變慢，能解釋索引為什麼有效",
            "知道快取該放哪裡，而不是每一個讀取都丟進 Redis",
            "可以跟沒有寫過程式的倉管窗口把規則問清楚",
        ],
        "focus": [
            {"title": "顧好出貨 API", "quote": "用 Python／FastAPI 設計並維護出貨與庫存 API",
             "meaning": "這是日常的主線：出貨、庫存的讀寫已經在跑，你要能改規則、補測試，而不是只做新功能。",
             "evidence": ["改過一條已經上線的查詢，並說得出上線後哪裡不一樣", "跟非工程的窗口對過一次規則，再寫進 API"],
             "story": "講一次你改過一條已經有人在用的 API"},
            {"title": "把查詢變快講清楚", "quote": "整理 PostgreSQL 查詢與索引，讓尖峰出貨時延遲維持穩定",
             "meaning": "他們在意的是尖峰，不是平均。面試會想聽你怎麼判斷是索引、寫法，還是根本不該查這麼多次。",
             "evidence": ["用前後延遲說明一次查詢改善", "講得出為什麼這個 WHERE 用得上索引"],
             "story": "講一次你把一條慢查詢變快的過程"},
            {"title": "容器是加分，不是門檻", "quote": "把服務放進 Docker，並協助既有環境往 Kubernetes 靠攏",
             "meaning": "Docker 是他們現在就在用的。Kubernetes 寫成「靠攏」，比較像團隊還沒完全過去，有經驗會加分。",
             "evidence": ["能說明 API、資料庫、快取怎麼在本機一起跑", "如果沒上過 Kubernetes，要誠實說，並講你會先補什麼"],
             "story": "講一次你怎麼把服務和它依賴的資料庫一起跑起來"},
        ],
        "experiences": [
            {"text": "Python 後端 API 有上線經驗", "kind": "must", "proof": "拿一段你負責到上線的 API 說明範圍"},
            {"text": "PostgreSQL 索引與慢查詢", "kind": "must", "proof": "準備一條你改過的查詢和前後延遲"},
            {"text": "Redis 或類似快取", "kind": "must", "proof": "說明你快取了什麼、為什麼不是全部快取"},
            {"text": "Docker", "kind": "must", "proof": "本機用 Compose 把 API 和資料庫一起跑也算"},
            {"text": "Kubernetes 部署", "kind": "plus", "proof": "沒有正式環境的話，不要寫進履歷；面試直接說還沒有"},
            {"text": "把改善講成一個故事", "kind": "plus", "proof": "用一次錯誤率或延遲的前後對比，不要只列技術名詞"},
        ],
        "signals": [
            "「下一個倉儲據點上線」代表有既有系統，面試會問你怎麼在不打斷出貨的情況改規則",
            "Kubernetes 放在條件後段，而且用「加分」，沒有實戰不會直接被刷掉",
            "要你跟倉管窗口釐清規則，代表他們會問一次跨角色溝通，不是只考語法",
        ],
    }


def _questions() -> list[dict]:
    return [
        {"category": "自我介紹", "difficulty": "basic", "followup_mode": "none", "followup_count": 1,
         "competency": "職涯敘事", "text": "請用一分鐘介紹你自己，並說明為什麼想來澄灣科技做後端。",
         "source_reason": "開場要聽得出現職和這個倉儲出貨職缺的關係",
         "expected_points": ["現在在做什麼", "跟職缺相關的一段經驗", "為什麼是這個團隊"],
         "followups": []},
        {"category": "技術深度", "difficulty": "medium", "followup_mode": "adaptive", "followup_count": 1,
         "competency": "PostgreSQL", "text": "你最近一次把 PostgreSQL 查詢變快，是怎麼判斷問題、最後改了什麼？",
         "source_reason": "職缺明確要求能解釋索引為什麼有效",
         "expected_points": ["怎麼觀察到慢", "改了什麼", "前後數字"],
         "followups": []},
        {"category": "系統設計", "difficulty": "medium", "followup_mode": "planned", "followup_count": 1,
         "competency": "API 邊界", "text": "如果出貨狀態要給倉庫現場每幾秒查一次，你會怎麼設計這支查詢 API？",
         "source_reason": "出貨尖峰的讀取是這份工作的日常",
         "expected_points": ["讀寫分離或快取的取捨", "什麼資料不能快取太久", "失敗時現場怎麼辦"],
         "followups": ["哪些欄位你會放進快取，哪些一定要回資料庫查？"]},
        {"category": "團隊合作", "difficulty": "basic", "followup_mode": "none", "followup_count": 1,
         "competency": "跨角色溝通", "text": "講一次你跟不會寫程式的窗口對過需求，最後 API 跟一開始想的不一樣。",
         "source_reason": "職缺寫了要和倉管窗口釐清出貨規則",
         "expected_points": ["對方原本怎麼描述", "你問了什麼", "規格怎麼改"],
         "followups": []},
        {"category": "情境題", "difficulty": "advanced", "followup_mode": "adaptive", "followup_count": 1,
         "competency": "上線取捨", "text": "尖峰出貨進行到一半，你發現剛上的查詢會鎖住同一批訂單。你當下會怎麼處理？",
         "source_reason": "他們在意的是不要打斷正在出貨的倉庫",
         "expected_points": ["先停止傷害", "怎麼確認影響範圍", "事後怎麼補"],
         "followups": []},
        {"category": "動機與規劃", "difficulty": "basic", "followup_mode": "none", "followup_count": 1,
         "competency": "職涯方向", "text": "這份工作有一段是在顧既有系統。你怎麼看「維護」和「做新功能」？",
         "source_reason": "職缺本質是維護已上線的出貨 API",
         "expected_points": ["對維護的具體看法", "跟自己經驗的連結"],
         "followups": []},
    ]


def _interview() -> list[dict]:
    """已完成的四題。第二題帶一個追問，整組分數依主題目 0.6、追問 0.4。"""
    return [
        {"order": 1, "category": "自我介紹", "difficulty": "basic", "followup_mode": "none", "followup_target": None,
         "text": "請用一分鐘介紹你自己，並說明為什麼想來澄灣科技做後端。",
         "competency": "職涯敘事",
         "transcript": "我是陳予安，現在在北岸雲端做後端，主要是倉儲客戶的訂單查詢 API，用 FastAPI 和 PostgreSQL。之前在楓橋數位寫會員系統的內部 API。想來澄灣是因為你們也是倉庫出貨，而且職缺寫的是把既有 API 顧好，這跟我現在在做的很接近。",
         "highlight": "職缺寫的是把既有 API 顧好",
         "score": 86, "duration_ms": 68000, "filler_count": 1, "filler_terms": {"嗯": 1}, "speech_rate": 210,
         "dimensions": {"structure": 88, "depth": 80, "fluency": 86, "job_fit": 90, "confidence": 84},
         "strengths": ["第一句就講出現職和技術", "有把澄灣的工作和自己現在的工作接上"],
         "improvements": ["「很接近」可以再補一個你想多學的點，例如尖峰出貨的延遲"],
         "better_answer": "我現在在北岸雲端負責倉儲訂單查詢。想來澄灣，是因為你們也是在顧已經上線的出貨 API，我可以把查詢變快的經驗帶過來，同時補上我還沒有的 Kubernetes。",
         "followup": None},
        {"order": 2, "category": "技術深度", "difficulty": "medium", "followup_mode": "adaptive", "followup_target": 1,
         "text": "你最近一次把 PostgreSQL 查詢變快，是怎麼判斷問題、最後改了什麼？",
         "competency": "PostgreSQL",
         "transcript": "北岸雲端的訂單查詢在出貨尖峰會慢。我先看慢查詢，發現出貨狀態加日期的條件沒有走到合適的索引，資料庫常常去掃一大段訂單。我補了一個條件索引，把 p95 從 800 毫秒降到 180 毫秒。重複查的那一段另外放進 Redis，不是全部查詢都快取。",
         "highlight": "p95 從 800 毫秒降到 180 毫秒",
         "score": 78, "duration_ms": 92000, "filler_count": 2, "filler_terms": {"就是": 2}, "speech_rate": 188,
         "dimensions": {"structure": 80, "depth": 84, "fluency": 74, "job_fit": 86, "confidence": 76},
         "strengths": ["有前後數字", "有說出是看慢查詢、不是憑感覺改"],
         "improvements": ["還沒有講這個索引的欄位順序為什麼這樣排"],
         "better_answer": "我先從慢查詢紀錄確認是出貨狀態加日期沒有走索引。條件索引把 p95 從 800 毫秒降到 180 毫秒。欄位把等值的狀態放前面、範圍的日期放後面，這個 WHERE 才用得上。",
         "followup": {
             "text": "那個條件索引的欄位你怎麼排？如果狀態的選擇性不高呢？",
             "transcript": "等值的出貨狀態放前面，日期的範圍放後面。狀態其實選擇性沒有很高，所以我另外確認過，大部分查詢都會再帶日期，索引才有變窄。如果只有狀態、沒有日期，我不會指望這個索引。",
             "highlight": "等值的出貨狀態放前面",
             "score": 71, "duration_ms": 54000, "filler_count": 1, "filler_terms": {"其實": 1}, "speech_rate": 196,
             "dimensions": {"structure": 74, "depth": 78, "fluency": 72, "job_fit": 76, "confidence": 68},
             "strengths": ["有回答欄位順序", "知道選擇性不高時這個索引不該被依賴"],
             "improvements": ["可以補一句你是用解釋計畫確認它真的走到索引"],
             "better_answer": "等值的狀態放前面、日期範圍放後面。我用解釋計畫確認尖峰那種查詢有走到索引；只有狀態、沒有日期的查詢，我不會指望它。",
         }},
        {"order": 3, "category": "系統設計", "difficulty": "medium", "followup_mode": "none", "followup_target": None,
         "text": "如果出貨狀態要給倉庫現場每幾秒查一次，你會怎麼設計這支查詢 API？",
         "competency": "API 邊界",
         "transcript": "現場每幾秒查一次，我不希望每個人都直接打到同一條訂單查詢。狀態可以短時間放進 Redis，但庫存數量這種會影響能不能出貨的數字，我還是會回資料庫，避免現場看到舊的數量。API 本身要能分頁，也要有一個很明確的錯誤，讓現場知道現在不該相信這次結果。",
         "highlight": "庫存數量這種會影響能不能出貨的數字",
         "score": 70, "duration_ms": 84000, "filler_count": 1, "filler_terms": {"可能": 1}, "speech_rate": 176,
         "dimensions": {"structure": 72, "depth": 70, "fluency": 68, "job_fit": 74, "confidence": 66},
         "strengths": ["有把可以快取和不能快取的資料分開"],
         "improvements": ["還沒有講快取失效的時間，以及資料庫已經改了但快取還沒過期時怎麼辦"],
         "better_answer": "狀態可以快取幾秒，庫存數量直接查資料庫。快取要能在出貨寫入時刪掉，而不是只等它自己過期，避免現場拿著舊狀態繼續作業。",
         "followup": None},
        {"order": 4, "category": "團隊合作", "difficulty": "basic", "followup_mode": "none", "followup_target": None,
         "text": "講一次你跟不會寫程式的窗口對過需求，最後 API 跟一開始想的不一樣。",
         "competency": "跨角色溝通",
         "transcript": "北岸的倉管一開始說「查得到今天的訂單就好」。我做完才發現他們說的今天，是倉庫交班的早上七點到隔天七點，不是日曆上的今天。後來查詢改成吃一個班次，而不是吃日期。這個是他們對著畫面跟我講的，我沒有自己猜。",
         "highlight": "倉庫交班的早上七點到隔天七點",
         "score": 82, "duration_ms": 76000, "filler_count": 0, "filler_terms": {}, "speech_rate": 204,
         "dimensions": {"structure": 84, "depth": 78, "fluency": 86, "job_fit": 88, "confidence": 80},
         "strengths": ["有一個具體的誤解和改動", "最後一句說清楚規格是問來的"],
         "improvements": ["可以補上改完之後你怎麼跟對方確認這次對了"],
         "better_answer": "他們說的今天是交班的七點到隔天七點。我改成 API 吃班次，並拿前一天的實際單據跟倉管對過，確認交班邊界沒有再差一小時。",
         "followup": None},
    ]


def _group(main_score: int, follow_score: int | None) -> tuple[int, int | None, int]:
    if follow_score is None:
        return main_score, None, 0
    avg = follow_score
    return round(main_score * 0.6 + avg * 0.4), avg, 1


def _prep_copy() -> dict:
    return {
        "match_score": 74,
        "verdict_title": "出貨 API 的經驗對得上",
        "verdict_text": "履歷已經在做倉儲訂單查詢，和澄灣的日常很近。差在 Kubernetes 還沒有實戰，以及有些改善還沒有寫成數字。這兩件事都補得了，不會擋掉第一輪。",
        "strengths": [
            "現職就是 Python／FastAPI 的訂單查詢 API，跟職缺的日常同一類",
            "有 PostgreSQL 和 Redis 的實際使用，不是只列在技能",
            "待過兩間公司，年資落在職缺要的兩年以上",
        ],
        "gaps": [
            "沒有 Kubernetes 的實戰。職缺寫成加分，履歷不要假裝會，但面試要講得出你從 Docker 往上補的路徑",
            "快取那條只寫錯誤率下降，沒有數字，講的時候容易被追問「下降多少」",
            "還沒有寫過怎麼在不打斷出貨的情況下收回一個有問題的版本",
        ],
        "directions": [
            {"label": "慢查詢與索引", "probability": 92},
            {"label": "出貨查詢的快取邊界", "probability": 84},
            {"label": "跟倉管對過的一次需求", "probability": 73},
            {"label": "不會的 Kubernetes 打算怎麼補", "probability": 68},
        ],
        "likely": [
            ("high", "你最近一次把查詢變快，前後差多少？", "職缺直接寫了要能把延遲的改善講清楚。", "先講你怎麼發現，再講改了什麼，最後才給數字。"),
            ("high", "哪些資料你不會放進 Redis？", "出貨現場最怕看到舊的庫存數量。", "用一個會影響能不能出貨的欄位當例子。"),
            ("medium", "你沒有 Kubernetes 經驗，如果團隊正在往那邊靠，你會怎麼開始？", "這是加分項，但誠實回答比硬湊名詞安全。", "講一個你已經會的 Docker 起點，不要答成你已經會操作叢集。"),
            ("medium", "講一次需求跟你一開始想的不一樣。", "職缺有跟倉管窗口合作。", "用交班時間那種具體誤解，不要只說溝通很重要。"),
        ],
        "checklist": [
            (True, "把訂單查詢的 p95 前後數字練到不用看稿"),
            (True, "準備條件索引的欄位順序，以及選擇性不高時你怎麼判斷"),
            (False, "寫下三個不會放進快取的出貨欄位，每個補一句原因"),
            (False, "用三句話說明：還沒有 Kubernetes，你會先從現有的 Docker Compose 補什麼"),
        ],
    }


def _career_copy() -> dict:
    return {
        "summary": "跟澄灣這種倉儲後端比，API 和 PostgreSQL 已經夠用。先補的是把成果講成數字，以及一份做得出來的 Kubernetes 練習，而不是再學一套新的網頁框架。",
        "readiness_score": 72,
        "strengths": [
            "有上線中的 Python API，而且領域就是倉儲出貨",
            "PostgreSQL、Redis 都有實際使用的段落可以拿出來講",
        ],
        "gaps": [
            {"skill": "Kubernetes", "severity": "high",
             "detail": "澄灣把它寫成加分。履歷不該先寫成會；用一個小服務練習部署，面試才講得出你做了什麼。"},
            {"skill": "成果量化", "severity": "medium",
             "detail": "查詢延遲已經有數字，Redis 那段還沒有。同一種講法可以套到錯誤率。"},
            {"skill": "上線後的收回", "severity": "low",
             "detail": "職缺在意尖峰不能被打斷。準備一次你怎麼判斷要先還原，而不是繼續修。"},
        ],
        "areas": [
            ("把現有成果講成數字", "high", "面試和履歷都用得上，而且你已經做過，只是還沒寫清楚。", [
                (True, "寫下訂單查詢 p95 的前後數字，和你改了哪一個索引"),
                (False, "為 Redis 那段補一個前後對比：錯誤率、慢查詢次數或資料庫負載，三選一"),
            ]),
            ("補一個做得出來的 Kubernetes 練習", "medium", "不要從叢集管理開始。先把你已經會的 API 放進去。", [
                (False, "用一個小的 FastAPI 服務，寫成可以建置的映像並在本機跑起來"),
                (False, "找一份教學把同一個映像部署上去，記下你實際下過的指令和踩到的一個錯誤"),
                (False, "用五句話寫下：你做了什麼、還沒做什麼，面試時照這段講"),
            ]),
        ],
        "job_match": 76,
        "job_reason": "現職的倉儲查詢和這個職缺幾乎是同一類工作，差在部署經驗和部分成果還沒有量化。",
        "job_gaps": ["沒有 Kubernetes 實戰", "快取的成果沒有數字"],
    }


async def _resume(conn, user_id):
    raw, parsed, analysis = _resume_body()
    digest = hashlib.sha256(raw.encode()).hexdigest()
    row = await conn.fetchrow(
        """SELECT id FROM resumes WHERE user_id = $1 AND filename = $2
            ORDER BY deleted_at NULLS FIRST, created_at DESC LIMIT 1""", user_id, RESUME_FILENAME)
    file_key = f"users/{user_id}/resumes/demo-chen-yuan.pdf"
    if row:
        rid = row["id"]
        await conn.execute(
            """UPDATE resumes SET filename = $2, mime_type = 'application/pdf', size_bytes = $3, file_key = $4,
                      sha256 = $5, parse_status = 'parsed', parsed_text = $6, parsed_json = $7, analysis_json = $8,
                      parse_error = NULL, deleted_at = NULL WHERE id = $1""",
            rid, RESUME_FILENAME, len(raw.encode()), file_key, digest, raw, parsed, analysis)
    else:
        rid = await conn.fetchval(
            """INSERT INTO resumes (user_id, filename, mime_type, size_bytes, file_key, sha256, is_primary,
                                    parse_status, parsed_text, parsed_json, analysis_json)
               VALUES ($1,$2,'application/pdf',$3,$4,$5,false,'parsed',$6,$7,$8) RETURNING id""",
            user_id, RESUME_FILENAME, len(raw.encode()), file_key, digest, raw, parsed, analysis)
    await conn.execute(
        "UPDATE resumes SET is_primary = false WHERE user_id = $1 AND is_primary AND deleted_at IS NULL AND id <> $2",
        user_id, rid)
    await conn.execute("UPDATE resumes SET is_primary = true WHERE id = $1", rid)
    return rid, parsed


async def _job(conn, user_id):
    copy = _job_copy()
    cat = await conn.fetchval("SELECT id FROM job_categories WHERE code = 'backend'")
    jid = await conn.fetchval(
        """
        INSERT INTO job_posts (
          source, owner_user_id, external_ref, company_name, title, city, location_text,
          employment_type, work_mode, work_mode_note, salary_text, salary_min, salary_max, salary_period,
          tags, about, summary, duties, requirements, category_id, seniority, source_site,
          work_language, is_foreign, raw_text, parse_status, search_text, status, review_status, posted_at, deleted_at)
        VALUES ('user',$1,$2,$3,$4,'台北市','台北市大安區','全職','hybrid','每週兩天遠端',
                '月薪 70,000–95,000',70000,95000,'month',$5,$6,$7,$8,$9,$10,'mid','demo',
                'zh',false,$11,'parsed',$12,'active','published', now() - interval '14 days', NULL)
        ON CONFLICT (source_site, external_ref) WHERE external_ref IS NOT NULL DO UPDATE SET
          source = 'user', owner_user_id = EXCLUDED.owner_user_id, company_name = EXCLUDED.company_name,
          title = EXCLUDED.title, city = EXCLUDED.city, location_text = EXCLUDED.location_text,
          employment_type = EXCLUDED.employment_type, work_mode = EXCLUDED.work_mode,
          work_mode_note = EXCLUDED.work_mode_note, salary_text = EXCLUDED.salary_text,
          salary_min = EXCLUDED.salary_min, salary_max = EXCLUDED.salary_max, salary_period = EXCLUDED.salary_period,
          tags = EXCLUDED.tags, about = EXCLUDED.about, summary = EXCLUDED.summary, duties = EXCLUDED.duties,
          requirements = EXCLUDED.requirements, category_id = EXCLUDED.category_id, seniority = EXCLUDED.seniority,
          work_language = EXCLUDED.work_language, raw_text = EXCLUDED.raw_text, parse_status = 'parsed',
          search_text = EXCLUDED.search_text, status = 'active', review_status = 'published', deleted_at = NULL
        RETURNING id
        """,
        user_id, JOB_REF, COMPANY, TITLE, copy["tags"], copy["about"], copy["summary"], copy["duties"],
        copy["requirements"], cat, copy["raw"], _search_text())
    insight = _insight()
    await conn.execute(
        """INSERT INTO job_insights (job_post_id, status, insight, prompt_version, error)
           VALUES ($1,'ready',$2,'demo_seed',NULL)
           ON CONFLICT (job_post_id) DO UPDATE SET status = 'ready', insight = EXCLUDED.insight,
             prompt_version = 'demo_seed', error = NULL""", jid, insight)
    return jid, copy


async def _target(conn, user_id, job_id, resume_id):
    return await conn.fetchval(
        """INSERT INTO target_jobs (user_id, job_post_id, resume_id, status, jd_outdated, last_practiced_at)
           VALUES ($1,$2,$3,'active',false, now() - interval '2 hours')
           ON CONFLICT (user_id, job_post_id) DO UPDATE SET resume_id = EXCLUDED.resume_id, status = 'active',
             jd_outdated = false, last_practiced_at = EXCLUDED.last_practiced_at
           RETURNING id""", user_id, job_id, resume_id)


async def _question_set(conn, user_id, target_id):
    set_id = await conn.fetchval(
        """INSERT INTO question_sets (user_id, target_job_id, status) VALUES ($1,$2,'ready')
           ON CONFLICT (target_job_id) DO UPDATE SET user_id = EXCLUDED.user_id, status = 'ready'
           RETURNING id""", user_id, target_id)
    await conn.execute(
        """UPDATE question_generations SET status = 'failed', error = 'demo seed replaced', finished_at = now()
            WHERE set_id = $1 AND status IN ('pending','running')""", set_id)
    await conn.execute("DELETE FROM question_set_items WHERE set_id = $1", set_id)
    ids = []
    for i, q in enumerate(_questions(), start=1):
        iid = await conn.fetchval(
            """INSERT INTO question_set_items (
                 set_id, order_no, category, difficulty, text, competency, expected_points, rubric,
                 source, source_reason, followup_mode, followup_count)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'ai',$9,$10,$11) RETURNING id""",
            set_id, i, q["category"], q["difficulty"], q["text"], q["competency"], q["expected_points"],
            {"look_for": q["expected_points"]}, q["source_reason"], q["followup_mode"], q["followup_count"])
        for n, text in enumerate(q["followups"], start=1):
            await conn.execute(
                """INSERT INTO question_set_followups (item_id, order_no, text, source) VALUES ($1,$2,$3,'ai')""",
                iid, n, text)
        ids.append(iid)
    return set_id, ids


async def _prep(conn, user_id, target_id, job_id, resume_id, item_ids):
    copy = _prep_copy()
    prep_id = await conn.fetchval(
        """INSERT INTO interview_preps (
             user_id, target_job_id, resume_id, job_post_id, status, match_score, verdict_title, verdict_text,
             strengths, gaps, directions, model, prompt_version, error)
           VALUES ($1,$2,$3,$4,'ready',$5,$6,$7,$8,$9,$10,'demo','demo_seed',NULL)
           ON CONFLICT (target_job_id) DO UPDATE SET user_id = EXCLUDED.user_id, resume_id = EXCLUDED.resume_id,
             job_post_id = EXCLUDED.job_post_id, status = 'ready', match_score = EXCLUDED.match_score,
             verdict_title = EXCLUDED.verdict_title, verdict_text = EXCLUDED.verdict_text,
             strengths = EXCLUDED.strengths, gaps = EXCLUDED.gaps, directions = EXCLUDED.directions,
             model = 'demo', prompt_version = 'demo_seed', error = NULL
           RETURNING id""",
        user_id, target_id, resume_id, job_id, copy["match_score"], copy["verdict_title"], copy["verdict_text"],
        copy["strengths"], copy["gaps"], copy["directions"])
    await conn.execute(
        """UPDATE prep_generations SET status = 'failed', error = 'demo seed replaced', finished_at = now()
            WHERE prep_id = $1 AND status IN ('pending','running')""", prep_id)
    await conn.execute("DELETE FROM prep_likely_questions WHERE prep_id = $1", prep_id)
    await conn.execute("DELETE FROM prep_checklist_items WHERE prep_id = $1", prep_id)
    for n, (priority, question, why, tip) in enumerate(copy["likely"], start=1):
        linked = item_ids[n - 1] if n <= len(item_ids) else None
        await conn.execute(
            """INSERT INTO prep_likely_questions (prep_id, order_no, question, why, tip, priority, source, question_set_item_id)
               VALUES ($1,$2,$3,$4,$5,$6,'initial',$7)""",
            prep_id, n, question, why, tip, priority, linked)
    for n, (checked, text) in enumerate(copy["checklist"], start=1):
        await conn.execute(
            """INSERT INTO prep_checklist_items (prep_id, text, is_checked, sort_order, source)
               VALUES ($1,$2,$3,$4,'initial')""", prep_id, text, checked, n)
    await conn.execute(
        """UPDATE interview_preps SET
             job_updated_at = (SELECT updated_at FROM job_posts WHERE id = $2),
             analyzed_at = (SELECT updated_at FROM resumes WHERE id = $3),
             resume_id = $3
           WHERE id = $1""", prep_id, job_id, resume_id)
    return prep_id


async def _revision(conn, user_id, resume_id, job_id):
    setup, cards, answers, result, review = _revision_content()
    rid = await conn.fetchval(
        """SELECT id FROM resume_revisions WHERE user_id = $1 AND setup->>'seed_key' = $2
            ORDER BY created_at LIMIT 1""", user_id, SEED_KEY)
    if rid is None:
        rid = await conn.fetchval(
            """INSERT INTO resume_revisions (
                 user_id, resume_id, target_job_ids, setup, status, cards, answers, result, decisions,
                 review, review_status, prompt_version, finished_at)
               VALUES ($1,$2,$3,$4,'ready',$5,$6,$7,'{}'::jsonb,$8,'ready','demo_seed', now()) RETURNING id""",
            user_id, resume_id, [job_id], setup, cards, answers, result, review)
    else:
        await conn.execute(
            """UPDATE resume_revisions SET resume_id = $2, target_job_ids = $3, setup = $4, status = 'ready',
                      stage = NULL, cards = $5, answers = $6, result = $7, decisions = '{}'::jsonb,
                      review = $8, review_status = 'ready', error = NULL, prompt_version = 'demo_seed', finished_at = now()
                WHERE id = $1""",
            rid, resume_id, [job_id], setup, cards, answers, result, review)
    await conn.execute(
        """DELETE FROM resume_revisions WHERE user_id = $1 AND setup->>'seed_key' = $2 AND id <> $3""",
        user_id, SEED_KEY, rid)
    return rid


async def _session(conn, user_id, target_id, job_id, resume_id, set_id, item_ids, parsed):
    snap_job = {"seed_key": SEED_KEY, "job_post_id": str(job_id), "company_name": COMPANY, "title": TITLE,
                "about": _job_copy()["about"], "duties": _job_copy()["duties"], "requirements": _job_copy()["requirements"],
                "tags": _job_copy()["tags"], "description": _job_copy()["raw"][:4000]}
    snap_resume = {"resume_id": str(resume_id), "summary": parsed["summary"], "skills": parsed["skills"],
                   "experiences": parsed["experiences"], "achievements": parsed["achievements"],
                   "projects": parsed["projects"]}
    sid = await conn.fetchval(
        """SELECT id FROM interview_sessions
            WHERE user_id = $1 AND COALESCE(job_snapshot->>'seed_key','') = $2
            ORDER BY created_at LIMIT 1""", user_id, SEED_KEY)
    if sid is None:
        sid = await conn.fetchval(
            """INSERT INTO interview_sessions (
                 user_id, target_job_id, job_post_id, resume_id, question_set_id, length_mode, persona, language,
                 voice_mode, status, phase, job_snapshot, resume_snapshot, planned_question_count,
                 recording_consent_at, started_at, ended_at, end_reason, duration_sec, state_version)
               VALUES ($1,$2,$3,$4,$5,'standard','real','zh','scripted','completed','done',$6,$7,4,
                       now() - interval '2 hours 16 minutes', now() - interval '2 hours 16 minutes',
                       now() - interval '2 hours', 'completed', 960, 1) RETURNING id""",
            user_id, target_id, job_id, resume_id, set_id, snap_job, snap_resume)
    else:
        await conn.execute(
            """UPDATE interview_sessions SET target_job_id = $2, job_post_id = $3, resume_id = $4, question_set_id = $5,
                      length_mode = 'standard', persona = 'real', language = 'zh', voice_mode = 'scripted',
                      status = 'completed', phase = 'done', current_question_id = NULL, current_attempt_id = NULL,
                      job_snapshot = $6, resume_snapshot = $7, planned_question_count = 4, end_reason = 'completed',
                      duration_sec = 960, recording_consent_at = now() - interval '2 hours 16 minutes',
                      started_at = now() - interval '2 hours 16 minutes', ended_at = now() - interval '2 hours'
                WHERE id = $1""",
            sid, target_id, job_id, resume_id, set_id, snap_job, snap_resume)
    await conn.execute(
        "UPDATE interview_sessions SET current_question_id = NULL, current_attempt_id = NULL WHERE user_id = $1 AND COALESCE(job_snapshot->>'seed_key','') = $2",
        user_id, SEED_KEY)
    await conn.execute(
        """DELETE FROM interview_sessions WHERE user_id = $1 AND id <> $2 AND COALESCE(job_snapshot->>'seed_key','') = $3""",
        user_id, sid, SEED_KEY)
    await conn.execute("DELETE FROM session_questions WHERE session_id = $1", sid)

    evals = []
    groups = []
    for q in _interview():
        qid = uuid.uuid4()
        source = item_ids[q["order"] - 1] if q["order"] <= len(item_ids) else None
        await conn.execute(
            """INSERT INTO session_questions (
                 id, session_id, source_item_id, kind, order_no, followup_no, followup_mode, followup_target,
                 category, difficulty, text, competency, expected_points, rubric, tts_status, status, asked_at)
               VALUES ($1,$2,$3,'main',$4,0,$5,$6,$7,$8,$9,$10,$11,$12,'not_needed','answered',
                       now() - interval '2 hours')""",
            qid, sid, source, q["order"], q["followup_mode"], q["followup_target"], q["category"], q["difficulty"],
            q["text"], q["competency"], [], {"look_for": []}, )
        evals.append(q)
        await _attempt(conn, sid, qid, q, q["order"], 0)
        fu = q["followup"]
        fu_score = None
        if fu:
            fid = uuid.uuid4()
            await conn.execute(
                """INSERT INTO session_questions (
                     id, session_id, parent_id, kind, order_no, followup_no, followup_source,
                     category, difficulty, text, competency, tts_status, status, asked_at)
                   VALUES ($1,$2,$3,'followup',$4,1,'adaptive_ai',$5,$6,$7,$8,'not_needed','answered',
                           now() - interval '2 hours')""",
                fid, sid, qid, q["order"], q["category"], q["difficulty"], fu["text"], q["competency"])
            evals.append(fu)
            await _attempt(conn, sid, fid, fu, q["order"], 1)
            fu_score = fu["score"]
        g, avg, n = _group(q["score"], fu_score)
        groups.append((qid, q["score"], avg, n, g))

    for qid, main, avg, n, g in groups:
        await conn.execute(
            """INSERT INTO question_group_scores (main_question_id, session_id, main_score, followup_avg, followup_count, group_score, weights)
               VALUES ($1,$2,$3,$4,$5,$6,$7)""",
            qid, sid, main, avg, n, g, {"main": 0.6, "followups": 0.4})
    dims_keys = ["structure", "depth", "fluency", "job_fit", "confidence"]
    dims = {k: round(sum(e["dimensions"][k] for e in evals) / len(evals)) for k in dims_keys}
    overall = round(sum(g for *_, g in groups) / len(groups))
    fillers = sum(e["filler_count"] for e in evals)
    avg_sec = round(sum(e["duration_ms"] for e in evals) / len(evals) / 1000)
    rate = round(sum(e["speech_rate"] for e in evals) / len(evals), 1)
    summary = "這場把現職的倉儲查詢和澄灣的工作接上了，查詢變快的那題有前後數字。追問裡索引的欄位順序還可以再講準一點，快取也還沒有說失效時怎麼辦。"
    focus = ["條件索引的欄位順序，用解釋計畫收尾", "哪些出貨資料不能快取，以及寫入時怎麼讓快取失效", "Kubernetes 還沒有實戰，用三句話講你會怎麼補"]
    await conn.execute(
        """INSERT INTO interview_reports (
             session_id, user_id, status, overall_score, dimension_scores, summary, focus_areas, filler_count,
             avg_answer_sec, speech_rate, answered_count, skipped_count, model, finished_at, error)
           VALUES ($1,$2,'ready',$3,$4,$5,$6,$7,$8,$9,4,0,'demo', now(), NULL)
           ON CONFLICT (session_id) DO UPDATE SET status = 'ready', overall_score = EXCLUDED.overall_score,
             prev_session_id = NULL, delta_vs_prev = NULL, dimension_scores = EXCLUDED.dimension_scores,
             summary = EXCLUDED.summary, focus_areas = EXCLUDED.focus_areas, filler_count = EXCLUDED.filler_count,
             avg_answer_sec = EXCLUDED.avg_answer_sec, speech_rate = EXCLUDED.speech_rate,
             answered_count = 4, skipped_count = 0, model = 'demo', finished_at = now(), error = NULL""",
        sid, user_id, overall, dims, summary, focus, fillers, avg_sec, rate)
    await conn.execute("UPDATE target_jobs SET last_practiced_at = (SELECT ended_at FROM interview_sessions WHERE id = $2) WHERE id = $1",
                       target_id, sid)
    return sid, overall


async def _attempt(conn, sid, qid, ev, order_no, followup_no):
    aid = uuid.uuid4()
    await conn.execute(
        """INSERT INTO answer_attempts (
             id, session_id, session_question_id, attempt_no, is_final, status, answer_started_at, answer_ended_at,
             audio_duration_ms, quick_transcript, final_transcript, transcript_status, stt_model, idempotency_key)
           VALUES ($1,$2,$3,1,true,'saved', now() - interval '2 hours', now() - interval '2 hours',
                   $4,$5,$5,'done','demo',$6)""",
        aid, sid, qid, ev["duration_ms"], ev["transcript"], f"{SEED_KEY}:{sid}:{order_no}:{followup_no}")
    await conn.execute(
        """INSERT INTO evaluations (
             attempt_id, session_id, session_question_id, status, score, dimensions, evidence, strengths, improvements,
             better_answer, highlight, filler_count, filler_terms, speech_rate, rubric_version, prompt_version, model, finished_at)
           VALUES ($1,$2,$3,'done',$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,'demo_seed','demo_seed','demo', now())""",
        aid, sid, qid, ev["score"], ev["dimensions"], [ev["highlight"]], ev["strengths"], ev["improvements"],
        ev["better_answer"], ev["highlight"], ev["filler_count"], ev["filler_terms"], ev["speech_rate"])


async def _career(conn, user_id, resume_id, job_id, target_id):
    copy = _career_copy()
    profile = {
        "self_intro": "我是陳予安，後端工程師，大約四年。現在在北岸雲端用 Python 維護倉儲客戶的訂單查詢，希望下一份工作還是做會上線的 API。",
        "experience_note": "正式環境還沒有部署過 Kubernetes。本機會用 Docker Compose 把 API、PostgreSQL 和 Redis 一起跑起來。",
        "portfolio_links": [],
        "resume_id": str(resume_id),
        "salary_min": 80000,
        "salary_period": "month",
        "industries": ["物流倉儲", "B2B 軟體"],
        "roles": ["後端工程師"],
        "duties_pref": "想繼續做 API 和資料庫，少一點官網或版面。",
        "work_hours": "可以配合上線，平常希望準時下班。",
        "locations": ["台北市"],
        "work_modes": ["hybrid"],
    }
    await conn.execute(
        """INSERT INTO career_profiles (
             user_id, self_intro, experience_note, portfolio_links, resume_id, salary_min, salary_period,
             industries, roles, duties_pref, work_hours, locations, work_modes)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
           ON CONFLICT (user_id) DO UPDATE SET self_intro = EXCLUDED.self_intro, experience_note = EXCLUDED.experience_note,
             portfolio_links = EXCLUDED.portfolio_links, resume_id = EXCLUDED.resume_id, salary_min = EXCLUDED.salary_min,
             salary_period = EXCLUDED.salary_period, industries = EXCLUDED.industries, roles = EXCLUDED.roles,
             duties_pref = EXCLUDED.duties_pref, work_hours = EXCLUDED.work_hours, locations = EXCLUDED.locations,
             work_modes = EXCLUDED.work_modes, updated_at = now()""",
        user_id, profile["self_intro"], profile["experience_note"], profile["portfolio_links"], resume_id,
        profile["salary_min"], profile["salary_period"], profile["industries"], profile["roles"], profile["duties_pref"],
        profile["work_hours"], profile["locations"], profile["work_modes"])
    snapshot = {**profile, "seed_key": SEED_KEY}
    await conn.execute(
        "DELETE FROM career_plans WHERE user_id = $1 AND profile_snapshot->>'seed_key' = $2", user_id, SEED_KEY)
    pid = await conn.fetchval(
        """INSERT INTO career_plans (
             user_id, resume_id, status, profile_snapshot, summary, readiness_score, strengths, gaps,
             target_job_ids, prompt_version, finished_at)
           VALUES ($1,$2,'ready',$3,$4,$5,$6,$7,$8,'demo_seed', now()) RETURNING id""",
        user_id, resume_id, snapshot, copy["summary"], copy["readiness_score"], copy["strengths"], copy["gaps"], [job_id])
    await conn.execute(
        """INSERT INTO career_plan_jobs (plan_id, job_post_id, found_by, match_score, reason, gaps)
           VALUES ($1,$2,'target',$3,$4,$5)""",
        pid, job_id, copy["job_match"], copy["job_reason"], copy["job_gaps"])
    for i, (title, priority, why, tasks) in enumerate(copy["areas"]):
        aid = await conn.fetchval(
            """INSERT INTO career_plan_areas (plan_id, title, why, priority, sort_order) VALUES ($1,$2,$3,$4,$5) RETURNING id""",
            pid, title, why, priority, i + 1)
        for n, (checked, text) in enumerate(tasks):
            await conn.execute(
                """INSERT INTO career_plan_tasks (area_id, plan_id, text, is_checked, sort_order) VALUES ($1,$2,$3,$4,$5)""",
                aid, pid, text, checked, n + 1)
    return pid


async def seed() -> dict:
    """寫入示範資料。呼叫端要先準備好連線池。ENV 不是 dev 時拒絕。"""
    if not settings.is_dev:
        raise RuntimeError(f"seed_demo 只允許 ENV=dev（目前 ENV={settings.env}）")
    async with db.transaction() as conn:
        user = await ensure_user(conn, restore_name=True)
        user_id = user["id"]
        resume_id, parsed = await _resume(conn, user_id)
        job_id, _copy = await _job(conn, user_id)
        target_id = await _target(conn, user_id, job_id, resume_id)
        set_id, item_ids = await _question_set(conn, user_id, target_id)
        await _prep(conn, user_id, target_id, job_id, resume_id, item_ids)
        revision_id = await _revision(conn, user_id, resume_id, job_id)
        session_id, overall = await _session(conn, user_id, target_id, job_id, resume_id, set_id, item_ids, parsed)
        plan_id = await _career(conn, user_id, resume_id, job_id, target_id)
    return {"email": DEMO_EMAIL, "user_id": str(user_id), "resume_id": str(resume_id), "job_id": str(job_id),
            "target_id": str(target_id), "revision_id": str(revision_id), "session_id": str(session_id),
            "plan_id": str(plan_id), "overall_score": overall}


async def _main() -> None:
    await db.init_pool()
    try:
        summary = await seed()
    finally:
        await db.close_pool()
    print("示範資料已寫入（可重複執行）。")
    print(f"  帳號　{summary['email']}　{DEMO_DISPLAY_NAME}")
    print(f"  職缺　{COMPANY}・{TITLE}")
    print(f"  履歷修改　#revise/{summary['revision_id']}")
    print(f"  職缺頁　#targets/{summary['target_id']}")
    print(f"  面試報告　#report/{summary['session_id']}　{summary['overall_score']} 分")
    print("登入頁會在 DEMO_LOGIN_ENABLED=true 且 ENV=dev 時出現「Demo 登入」。")


def main() -> None:
    if not settings.is_dev:
        _die(f"拒絕執行：seed_demo 只允許 ENV=dev（目前 ENV={settings.env}）。正式環境不會寫入示範資料。")
    asyncio.run(_main())


if __name__ == "__main__":
    main()
