DROP VIEW IF EXISTS marts.quality_latest;
DROP VIEW IF EXISTS marts.run_audit;
DROP TABLE IF EXISTS marts.kpi_overview;
DROP TABLE IF EXISTS marts.top_outliers;
DROP TABLE IF EXISTS marts.error_breakdown;
DROP TABLE IF EXISTS marts.state_risk;
DROP TABLE IF EXISTS marts.fraud_by_segment;
DROP TABLE IF EXISTS marts.mcc_concentration;
DROP TABLE IF EXISTS marts.monthly_volume;
DROP TABLE IF EXISTS marts.daily_volume;

CREATE TABLE marts.daily_volume AS
SELECT
    f.txn_date,
    f.channel,
    count(*)                                                     AS txn_count,
    count(*) FILTER (WHERE NOT f.is_refund)                      AS purchase_count,
    count(*) FILTER (WHERE f.is_refund)                          AS refund_count,
    coalesce(sum(f.amount) FILTER (WHERE NOT f.is_refund), 0)    AS gross_amount,
    coalesce(-sum(f.amount) FILTER (WHERE f.is_refund), 0)       AS refund_amount,
    sum(f.amount)                                                AS net_amount,
    round(avg(f.amount) FILTER (WHERE NOT f.is_refund), 2)       AS avg_ticket,
    count(*) FILTER (WHERE f.is_labeled)                         AS labeled_count,
    count(*) FILTER (WHERE f.is_fraud)                           AS fraud_count,
    round(count(*) FILTER (WHERE f.is_fraud)::double
          / nullif(count(*) FILTER (WHERE f.is_labeled), 0), 6)  AS fraud_rate,
    count(*) FILTER (WHERE f.is_outlier_iqr)                     AS outlier_iqr_count,
    count(*) FILTER (WHERE f.is_outlier_z)                       AS outlier_z_count,
    count(*) FILTER (WHERE f.has_error)                          AS error_count
FROM core.fact_transactions AS f
GROUP BY f.txn_date, f.channel;

CREATE TABLE marts.monthly_volume AS
SELECT
    date_trunc('month', d.txn_date)::date                         AS month_start,
    d.channel,
    sum(d.txn_count)                                              AS txn_count,
    sum(d.purchase_count)                                         AS purchase_count,
    sum(d.refund_count)                                           AS refund_count,
    sum(d.gross_amount)                                           AS gross_amount,
    sum(d.refund_amount)                                          AS refund_amount,
    sum(d.net_amount)                                             AS net_amount,
    round(sum(d.gross_amount) / nullif(sum(d.purchase_count), 0), 2) AS avg_ticket,
    sum(d.labeled_count)                                          AS labeled_count,
    sum(d.fraud_count)                                            AS fraud_count,
    round(sum(d.fraud_count)::double / nullif(sum(d.labeled_count), 0), 6) AS fraud_rate,
    sum(d.outlier_iqr_count)                                      AS outlier_iqr_count,
    sum(d.outlier_z_count)                                        AS outlier_z_count,
    sum(d.error_count)                                            AS error_count
FROM marts.daily_volume AS d
GROUP BY 1, 2;

CREATE TABLE marts.mcc_concentration AS
WITH by_mcc AS (
    SELECT
        f.mcc,
        count(*)                                                    AS txn_count,
        count(DISTINCT f.merchant_id)                               AS merchant_count,
        coalesce(sum(f.amount) FILTER (WHERE NOT f.is_refund), 0)   AS gross_amount,
        round(avg(f.amount) FILTER (WHERE NOT f.is_refund), 2)      AS avg_ticket,
        count(*) FILTER (WHERE f.is_labeled)                        AS labeled_count,
        count(*) FILTER (WHERE f.is_fraud)                          AS fraud_count,
        count(*) FILTER (WHERE f.is_outlier_iqr)                    AS outlier_iqr_count
    FROM core.fact_transactions AS f
    GROUP BY f.mcc
),
ranked AS (
    SELECT
        b.*,
        b.gross_amount / nullif(sum(b.gross_amount) OVER (), 0)                          AS amount_share,
        b.txn_count::double / nullif(sum(b.txn_count) OVER (), 0)                       AS txn_share,
        row_number() OVER (ORDER BY b.gross_amount DESC, b.mcc)                          AS amount_rank
    FROM by_mcc AS b
)
SELECT
    r.mcc,
    coalesce(m.description, 'MCC ' || CAST(r.mcc AS varchar))                                            AS mcc_description,
    coalesce(m.mcc_group, 'Other')                                                      AS mcc_group,
    r.amount_rank,
    r.txn_count,
    r.merchant_count,
    r.gross_amount,
    round(r.amount_share, 6)                                                            AS amount_share,
    round(sum(r.amount_share) OVER (ORDER BY r.amount_rank), 6)                         AS cumulative_amount_share,
    round(r.txn_share, 6)                                                               AS txn_share,
    r.avg_ticket,
    r.labeled_count,
    r.fraud_count,
    round(r.fraud_count::double / nullif(r.labeled_count, 0), 6)                       AS fraud_rate,
    round(r.outlier_iqr_count::double / nullif(r.txn_count, 0), 6)                     AS outlier_rate
FROM ranked AS r
LEFT JOIN core.dim_mcc AS m ON m.mcc = r.mcc;

CREATE TABLE marts.fraud_by_segment AS
SELECT
    f.channel,
    coalesce(c.card_brand, 'Unknown')                         AS card_brand,
    coalesce(c.card_type, 'Unknown')                          AS card_type,
    coalesce(u.credit_score_band, 'Unknown')                  AS credit_score_band,
    count(*)                                                   AS txn_count,
    coalesce(sum(f.amount) FILTER (WHERE NOT f.is_refund), 0)  AS gross_amount,
    round(avg(f.amount) FILTER (WHERE NOT f.is_refund), 2)     AS avg_ticket,
    count(*) FILTER (WHERE f.is_labeled)                       AS labeled_count,
    count(*) FILTER (WHERE f.is_fraud)                         AS fraud_count,
    round(count(*) FILTER (WHERE f.is_fraud)::double
          / nullif(count(*) FILTER (WHERE f.is_labeled), 0), 6) AS fraud_rate,
    round(count(*) FILTER (WHERE f.is_outlier_iqr)::double / count(*), 6) AS outlier_rate
FROM core.fact_transactions AS f
LEFT JOIN core.dim_card AS c ON c.card_id = f.card_id
LEFT JOIN core.dim_client AS u ON u.client_id = f.client_id
GROUP BY 1, 2, 3, 4;

CREATE TABLE marts.state_risk AS
SELECT
    f.merchant_state,
    count(*)                                                   AS txn_count,
    coalesce(sum(f.amount) FILTER (WHERE NOT f.is_refund), 0)  AS gross_amount,
    round(avg(f.amount) FILTER (WHERE NOT f.is_refund), 2)     AS avg_ticket,
    count(*) FILTER (WHERE f.is_labeled)                       AS labeled_count,
    count(*) FILTER (WHERE f.is_fraud)                         AS fraud_count,
    round(count(*) FILTER (WHERE f.is_fraud)::double
          / nullif(count(*) FILTER (WHERE f.is_labeled), 0), 6) AS fraud_rate,
    round(count(*) FILTER (WHERE f.is_outlier_iqr)::double / count(*), 6) AS outlier_rate
FROM core.fact_transactions AS f
GROUP BY f.merchant_state;

CREATE TABLE marts.error_breakdown AS
SELECT
    e.error_type,
    count(*)                                                    AS txn_count,
    count(*) FILTER (WHERE e.is_labeled)                        AS labeled_count,
    count(*) FILTER (WHERE e.is_fraud)                          AS fraud_count,
    round(count(*) FILTER (WHERE e.is_fraud)::double
          / nullif(count(*) FILTER (WHERE e.is_labeled), 0), 6)  AS fraud_rate
FROM (
    SELECT trim(unnest(string_split(f.errors, ','))) AS error_type, f.is_labeled, f.is_fraud
    FROM core.fact_transactions AS f
    WHERE f.has_error
) AS e
GROUP BY 1;

CREATE TABLE marts.top_outliers AS
SELECT
    f.transaction_id,
    f.txn_ts,
    f.client_id,
    f.card_id,
    f.amount,
    f.channel,
    f.merchant_state,
    f.mcc,
    coalesce(m.description, 'MCC ' || CAST(f.mcc AS varchar))    AS mcc_description,
    round(f.z_score::double, 2)                AS z_score,
    f.is_outlier_iqr,
    f.is_outlier_z,
    f.is_fraud,
    f.has_error
FROM core.fact_transactions AS f
LEFT JOIN core.dim_mcc AS m ON m.mcc = f.mcc
WHERE f.is_outlier_iqr OR f.is_outlier_z
ORDER BY f.z_score DESC NULLS LAST
LIMIT 1000;

CREATE TABLE marts.kpi_overview AS
WITH base AS (
    SELECT
        count(*)                                                    AS txn_count,
        count(DISTINCT f.card_id)                                   AS active_cards,
        count(DISTINCT f.client_id)                                 AS active_clients,
        count(DISTINCT f.merchant_id)                               AS active_merchants,
        min(f.txn_date)                                             AS first_date,
        max(f.txn_date)                                             AS last_date,
        coalesce(sum(f.amount) FILTER (WHERE NOT f.is_refund), 0)   AS gross_amount,
        sum(f.amount)                                               AS net_amount,
        round(avg(f.amount) FILTER (WHERE NOT f.is_refund), 2)      AS avg_ticket,
        quantile_cont(f.amount, 0.5) FILTER (WHERE NOT f.is_refund)  AS median_ticket,
        count(*) FILTER (WHERE f.is_refund)                         AS refund_count,
        count(*) FILTER (WHERE f.is_labeled)                        AS labeled_count,
        count(*) FILTER (WHERE f.is_fraud)                          AS fraud_count,
        coalesce(sum(f.amount) FILTER (WHERE f.is_fraud AND NOT f.is_refund), 0) AS fraud_amount,
        count(*) FILTER (WHERE f.is_outlier_iqr)                    AS outlier_iqr_count,
        count(*) FILTER (WHERE f.is_outlier_z)                      AS outlier_z_count,
        count(*) FILTER (WHERE f.has_error)                         AS error_count
    FROM core.fact_transactions AS f
),
concentration AS (
    SELECT
        round(sum(power(amount_share * 100, 2)), 1)                 AS hhi_mcc,
        max(cumulative_amount_share) FILTER (WHERE amount_rank = 10) AS top10_mcc_share,
        count(*)                                                    AS distinct_mcc
    FROM marts.mcc_concentration
)
SELECT
    b.txn_count,
    b.active_cards,
    b.active_clients,
    b.active_merchants,
    b.first_date,
    b.last_date,
    b.gross_amount,
    b.net_amount,
    b.avg_ticket,
    round(b.median_ticket::double, 2)                              AS median_ticket,
    round(b.refund_count::double / nullif(b.txn_count, 0), 6)       AS refund_rate,
    round(b.labeled_count::double / nullif(b.txn_count, 0), 6)      AS label_coverage,
    b.fraud_count,
    round(b.fraud_count::double / nullif(b.labeled_count, 0), 6)    AS fraud_rate,
    round(b.fraud_amount / nullif(b.gross_amount, 0), 6)             AS fraud_amount_share,
    round(b.outlier_iqr_count::double / nullif(b.txn_count, 0), 6)  AS outlier_iqr_rate,
    round(b.outlier_z_count::double / nullif(b.txn_count, 0), 6)    AS outlier_z_rate,
    round(b.error_count::double / nullif(b.txn_count, 0), 6)        AS error_rate,
    c.distinct_mcc,
    c.hhi_mcc,
    coalesce(c.top10_mcc_share, 1)                                   AS top10_mcc_share,
    now()                                                            AS refreshed_at
FROM base AS b
CROSS JOIN concentration AS c;

CREATE OR REPLACE VIEW marts.run_audit AS
SELECT
    r.run_id,
    r.started_at,
    r.finished_at,
    round(date_diff('millisecond', r.started_at, r.finished_at) / 1000.0, 1) AS duration_seconds,
    r.status,
    r.source,
    r.rows_read,
    r.rows_loaded,
    r.rows_rejected,
    r.rows_duplicated,
    r.labels_loaded,
    round(r.rows_rejected::double / nullif(r.rows_read, 0), 6)            AS reject_rate,
    coalesce(q.checks_total, 0)                                            AS checks_total,
    coalesce(q.checks_failed, 0)                                           AS checks_failed,
    r.error_message
FROM audit.pipeline_runs AS r
LEFT JOIN (
    SELECT
        run_id,
        count(*)                          AS checks_total,
        count(*) FILTER (WHERE NOT passed) AS checks_failed
    FROM audit.quality_checks
    GROUP BY run_id
) AS q ON q.run_id = r.run_id;

CREATE OR REPLACE VIEW marts.quality_latest AS
SELECT
    q.run_id,
    q.check_name,
    q.severity,
    q.passed,
    q.observed,
    q.threshold,
    q.details,
    q.checked_at
FROM audit.quality_checks AS q
WHERE q.run_id = (
    SELECT r.run_id
    FROM audit.pipeline_runs AS r
    WHERE EXISTS (SELECT 1 FROM audit.quality_checks c WHERE c.run_id = r.run_id)
    ORDER BY r.started_at DESC
    LIMIT 1
);
