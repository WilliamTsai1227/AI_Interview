-- 在正式環境跑（只讀）：kubectl exec -i -n ai-interview db-0 -- psql -U ai ai_interview < deploy/ec2/ai-cost.sql
-- 只用 -i、不要加 -t，否則讀不到檔案。改期間：把下面的 days 改成想看的天數。
-- AI 成本報表（唯讀）。期間預設最近 14 天；匯率 1 USD = 32 TWD；1 點收入用最便宜的 NT$299 包估：299 / 140 ≈ NT$2.14
\set days 14
\set twd 32
\set pt_twd 2.14

-- ① 各功能（purpose）× 模型：呼叫次數、失敗率、每次平均／P95 成本、總成本、P95 延遲
SELECT purpose, model,
       count(*)                                                        AS calls,
       round(100.0 * count(*) FILTER (WHERE status <> 'ok') / count(*), 1) AS fail_pct,
       round(avg(cost_usd) * :twd, 3)                                  AS avg_twd,
       round((percentile_cont(0.95) WITHIN GROUP (ORDER BY cost_usd) * :twd)::numeric, 3) AS p95_twd,
       round(sum(cost_usd) * :twd, 1)                                  AS total_twd,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)::int   AS p95_ms
  FROM llm_calls
 WHERE created_at >= now() - make_interval(days => :days) AND model <> 'fake'
 GROUP BY purpose, model
 ORDER BY total_twd DESC NULLS LAST;

-- ② 每一種面試：每場 AI 成本 vs 實際扣的點數（只算已結算的場次）
WITH s AS (
  SELECT c.ref_id AS session_id, c.charged, c.detail->>'label' AS kind
    FROM credit_charges c
   WHERE c.feature = 'interview' AND c.status = 'settled'
     AND c.created_at >= now() - make_interval(days => :days)
), cost AS (
  SELECT l.session_id, sum(l.cost_usd) AS usd FROM llm_calls l JOIN s ON s.session_id = l.session_id GROUP BY l.session_id
)
SELECT s.kind,
       count(*)                                             AS sessions,
       round(avg(s.charged), 1)                             AS avg_points,
       round(avg(COALESCE(cost.usd, 0)) * :twd, 2)          AS avg_cost_twd,
       round(max(COALESCE(cost.usd, 0)) * :twd, 2)          AS max_cost_twd,
       round(avg(s.charged) * :pt_twd, 2)                   AS avg_revenue_twd,
       round(100 * (1 - avg(COALESCE(cost.usd, 0)) * :twd / NULLIF(avg(s.charged) * :pt_twd, 0)), 1) AS margin_pct
  FROM s LEFT JOIN cost ON cost.session_id = s.session_id
 GROUP BY s.kind
 ORDER BY sessions DESC;

-- ③ 面試以外的功能：期間內 AI 總成本 ÷ 扣點次數（同一組功能的成本攤到每次扣點，是估計值）
WITH cost AS (
  SELECT CASE
           WHEN purpose IN ('jd_parse','question_gen','rubric','prep','job_insight','embedding') THEN '職缺（新增／重新出題／再出題）'
           WHEN purpose = 'prep_more'                    THEN '再多幾題建議'
           WHEN purpose IN ('career_repo','career_plan') THEN '能力落差分析'
           WHEN purpose LIKE 'revision\_%'               THEN '履歷修改'
           WHEN purpose = 'resume_parse'                 THEN '上傳履歷'
           WHEN purpose = 'assistant'                    THEN '找職缺助理'
         END AS grp,
         sum(cost_usd) AS usd
    FROM llm_calls
   WHERE created_at >= now() - make_interval(days => :days) AND user_id IS NOT NULL AND session_id IS NULL
   GROUP BY 1
), charges AS (
  SELECT CASE
           WHEN feature IN ('target_create','target_regenerate','questions_generate') THEN '職缺（新增／重新出題／再出題）'
           WHEN feature = 'prep_more'       THEN '再多幾題建議'
           WHEN feature = 'career_plan'     THEN '能力落差分析'
           WHEN feature = 'resume_revision' THEN '履歷修改'
           WHEN feature = 'resume_parse'    THEN '上傳履歷'
           WHEN feature = 'assistant_chat'  THEN '找職缺助理'
         END AS grp,
         count(*) AS n, sum(charged) AS points
    FROM credit_charges
   WHERE feature <> 'interview' AND status = 'settled' AND created_at >= now() - make_interval(days => :days)
   GROUP BY 1
)
SELECT cost.grp,
       charges.n                                                     AS charges,
       round(cost.usd * :twd, 1)                                     AS total_cost_twd,
       round(cost.usd * :twd / NULLIF(charges.n, 0), 2)              AS cost_per_charge_twd,
       round(charges.points::numeric / NULLIF(charges.n, 0), 1)      AS points_per_charge,
       round(charges.points * :pt_twd / NULLIF(charges.n, 0), 2)     AS revenue_per_charge_twd,
       round(100 * (1 - cost.usd * :twd / NULLIF(charges.points * :pt_twd, 0)), 1) AS margin_pct
  FROM cost LEFT JOIN charges ON charges.grp = cost.grp
 WHERE cost.grp IS NOT NULL
 ORDER BY total_cost_twd DESC NULLS LAST;
