"""Notion 裡的紀錄分類：每一類是「AI Interview」頁面裡的一個 inline 資料庫，每筆紀錄是資料庫裡的一頁。

要新增一類紀錄（例如題庫、面試建議），在 DATABASES 加一筆，再寫一個把資料轉成 properties＋內容的函式，
呼叫 service.upsert_record() 就好；步驟見 .claude/skills/notion-records/SKILL.md。
欄位名稱一旦上線就不要改：使用者 Notion 裡已經建好的資料庫不會跟著改，寫入會失敗。
"""
from dataclasses import dataclass

ROOT_TITLE = "AI Interview"
ROOT_ICON = "🎯"
ROOT_INTRO = ("AI Interview 會把你的紀錄放在這個頁面：每一類紀錄是一個資料庫（例如「面試報告」），"
              "每次匯出是資料庫裡的一筆。可以自由加欄位、改檢視，但請不要改既有欄位的名稱。")


@dataclass(frozen=True)
class Database:
    key: str          # 程式裡用的代號，也存在 notion_records.database_key
    title: str        # Notion 裡的資料庫名稱；在使用者選的頁面裡用這個名稱找既有的資料庫
    icon: str
    description: str
    schema: str       # notion-create-database 的 CREATE TABLE（欄位名稱要跟寫入時的 properties 一致）


DATABASES: dict[str, Database] = {
    "interview_reports": Database(
        key="interview_reports", title="面試報告", icon="🎤",
        description="每一場模擬面試的報告：總分、五個面向、逐題回顧。由 AI Interview 匯出。",
        schema=('CREATE TABLE ("面試" TITLE, "公司" RICH_TEXT, "總分" NUMBER, "比上次" NUMBER, '
                "\"面試官\" SELECT('溫和引導':green, '真實模擬':blue, '壓力面試':red), "
                '"題數" NUMBER, "日期" DATE, "報告連結" URL)'),
    ),
}


def get(key: str) -> Database:
    return DATABASES[key]
