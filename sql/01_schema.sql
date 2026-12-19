CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS marts;
CREATE SCHEMA IF NOT EXISTS audit;

CREATE SEQUENCE IF NOT EXISTS audit.quality_checks_seq;
CREATE SEQUENCE IF NOT EXISTS raw.transactions_rejected_seq;

CREATE TABLE IF NOT EXISTS audit.pipeline_runs (
    run_id            varchar PRIMARY KEY DEFAULT CAST(uuid() AS varchar),
    started_at        timestamptz NOT NULL DEFAULT now(),
    finished_at       timestamptz,
    status            varchar NOT NULL DEFAULT 'running'
                      CHECK (status IN ('running', 'success', 'failed', 'failed_quality')),
    source            varchar NOT NULL,
    rows_read         bigint NOT NULL DEFAULT 0,
    rows_loaded       bigint NOT NULL DEFAULT 0,
    rows_rejected     bigint NOT NULL DEFAULT 0,
    rows_duplicated   bigint NOT NULL DEFAULT 0,
    labels_loaded     bigint NOT NULL DEFAULT 0,
    parameters        json NOT NULL DEFAULT '{}',
    step_seconds      json NOT NULL DEFAULT '{}',
    error_message     varchar
);

CREATE TABLE IF NOT EXISTS audit.quality_checks (
    check_id      bigint PRIMARY KEY DEFAULT nextval('audit.quality_checks_seq'),
    run_id        varchar NOT NULL,
    check_name    varchar NOT NULL,
    severity      varchar NOT NULL CHECK (severity IN ('error', 'warning')),
    passed        boolean NOT NULL,
    observed      double,
    threshold     double,
    details       varchar,
    checked_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS raw.mcc_codes (
    mcc           integer PRIMARY KEY,
    description   varchar NOT NULL
);

CREATE TABLE IF NOT EXISTS raw.cards (
    card_id                integer PRIMARY KEY,
    client_id              integer NOT NULL,
    card_brand             varchar,
    card_type              varchar,
    has_chip               boolean,
    num_cards_issued       smallint,
    credit_limit           numeric(14, 2),
    acct_open_date         date,
    expires_on             date,
    year_pin_last_changed  smallint,
    card_on_dark_web       boolean
);

CREATE TABLE IF NOT EXISTS raw.users (
    client_id          integer PRIMARY KEY,
    current_age        smallint,
    retirement_age     smallint,
    birth_year         smallint,
    birth_month        smallint,
    gender             varchar,
    latitude           double precision,
    longitude          double precision,
    per_capita_income  numeric(14, 2),
    yearly_income      numeric(14, 2),
    total_debt         numeric(14, 2),
    credit_score       smallint,
    num_credit_cards   smallint
);

CREATE TABLE IF NOT EXISTS raw.fraud_labels (
    transaction_id  bigint PRIMARY KEY,
    is_fraud        boolean NOT NULL
);

CREATE TABLE IF NOT EXISTS raw.transactions (
    transaction_id  bigint PRIMARY KEY,
    txn_ts          timestamp NOT NULL,
    client_id       integer NOT NULL,
    card_id         integer NOT NULL,
    amount          numeric(12, 2) NOT NULL,
    channel         varchar NOT NULL CHECK (channel IN ('chip', 'swipe', 'online')),
    merchant_id     integer,
    merchant_city   varchar,
    merchant_state  varchar,
    merchant_zip    varchar,
    mcc             integer NOT NULL,
    errors          varchar,
    error_count     smallint NOT NULL DEFAULT 0,
    is_refund       boolean NOT NULL
);

CREATE TABLE IF NOT EXISTS raw.transactions_rejected (
    rejected_id  bigint PRIMARY KEY DEFAULT nextval('raw.transactions_rejected_seq'),
    run_id       varchar NOT NULL,
    reasons      varchar NOT NULL,
    source_row   json NOT NULL,
    rejected_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS core.amount_profile (
    mcc            integer PRIMARY KEY,
    n              bigint NOT NULL,
    mean_amount    double precision NOT NULL,
    std_amount     double precision NOT NULL,
    q1             double precision NOT NULL,
    q3             double precision NOT NULL,
    iqr            double precision NOT NULL,
    lower_bound    double precision NOT NULL,
    upper_bound    double precision NOT NULL,
    iqr_k          double precision NOT NULL,
    z_threshold    double precision NOT NULL,
    run_id         varchar NOT NULL
);

CREATE OR REPLACE VIEW core.dim_mcc AS
SELECT
    m.mcc,
    m.description,
    CASE
        WHEN m.mcc BETWEEN 3000 AND 3999 THEN 'Travel and lodging'
        WHEN m.mcc BETWEEN 4000 AND 4799 THEN 'Transportation'
        WHEN m.mcc BETWEEN 4800 AND 4999 THEN 'Utilities and telecom'
        WHEN m.mcc BETWEEN 5000 AND 5599 THEN 'Retail and groceries'
        WHEN m.mcc BETWEEN 5600 AND 5699 THEN 'Clothing and accessories'
        WHEN m.mcc BETWEEN 5700 AND 7299 THEN 'Miscellaneous retail and services'
        WHEN m.mcc BETWEEN 7300 AND 7999 THEN 'Business services and entertainment'
        WHEN m.mcc BETWEEN 8000 AND 8999 THEN 'Health, education and professional services'
        ELSE 'Other'
    END AS mcc_group
FROM raw.mcc_codes AS m;

CREATE OR REPLACE VIEW core.dim_card AS
SELECT
    c.card_id,
    c.client_id,
    c.card_brand,
    c.card_type,
    c.has_chip,
    c.num_cards_issued,
    c.credit_limit,
    CASE
        WHEN c.credit_limit IS NULL THEN 'Unknown'
        WHEN c.credit_limit < 5000 THEN '< 5k'
        WHEN c.credit_limit < 15000 THEN '5k - 15k'
        WHEN c.credit_limit < 30000 THEN '15k - 30k'
        ELSE '30k+'
    END AS credit_limit_band,
    c.acct_open_date,
    c.expires_on,
    c.card_on_dark_web
FROM raw.cards AS c;

CREATE OR REPLACE VIEW core.dim_client AS
SELECT
    u.client_id,
    u.current_age,
    CASE
        WHEN u.current_age IS NULL THEN 'Unknown'
        WHEN u.current_age < 30 THEN '18-29'
        WHEN u.current_age < 45 THEN '30-44'
        WHEN u.current_age < 60 THEN '45-59'
        ELSE '60+'
    END AS age_band,
    u.gender,
    u.yearly_income,
    u.total_debt,
    CASE WHEN u.yearly_income > 0 THEN round(u.total_debt / u.yearly_income, 2) END AS debt_to_income,
    u.credit_score,
    CASE
        WHEN u.credit_score IS NULL THEN 'Unknown'
        WHEN u.credit_score < 580 THEN 'Poor (<580)'
        WHEN u.credit_score < 670 THEN 'Fair (580-669)'
        WHEN u.credit_score < 740 THEN 'Good (670-739)'
        ELSE 'Excellent (740+)'
    END AS credit_score_band,
    u.num_credit_cards
FROM raw.users AS u;

CREATE OR REPLACE VIEW core.fact_transactions AS
SELECT
    t.transaction_id,
    t.txn_ts,
    t.txn_ts::date AS txn_date,
    t.client_id,
    t.card_id,
    t.amount,
    t.channel,
    t.merchant_id,
    t.merchant_city,
    coalesce(t.merchant_state, CASE WHEN t.channel = 'online' THEN 'ONLINE' ELSE 'SIN DATO' END) AS merchant_state,
    t.mcc,
    t.errors,
    t.error_count,
    t.error_count > 0 AS has_error,
    t.is_refund,
    l.is_fraud,
    l.transaction_id IS NOT NULL AS is_labeled,
    CASE
        WHEN t.amount > 0 AND p.std_amount > 0 THEN (t.amount - p.mean_amount) / p.std_amount
    END AS z_score,
    coalesce(t.amount > 0 AND (t.amount > p.upper_bound OR t.amount < p.lower_bound), false) AS is_outlier_iqr,
    coalesce(t.amount > 0 AND p.std_amount > 0 AND abs((t.amount - p.mean_amount) / p.std_amount) > p.z_threshold, false) AS is_outlier_z
FROM raw.transactions AS t
LEFT JOIN raw.fraud_labels AS l ON l.transaction_id = t.transaction_id
LEFT JOIN core.amount_profile AS p ON p.mcc = t.mcc;

CREATE OR REPLACE VIEW core.dim_date AS
WITH bounds AS (
    SELECT
        coalesce(min(txn_ts)::date, current_date) AS first_day,
        coalesce(max(txn_ts)::date, current_date) AS last_day
    FROM raw.transactions
),
days AS (
    SELECT unnest(generate_series(first_day::timestamp, last_day::timestamp, INTERVAL 1 DAY))::date AS d
    FROM bounds
)
SELECT
    d AS date_day,
    extract(year FROM d)::int AS year,
    extract(quarter FROM d)::int AS quarter,
    extract(month FROM d)::int AS month,
    strftime(d, '%Y-%m') AS year_month,
    extract(isodow FROM d)::int AS iso_weekday,
    extract(isodow FROM d) IN (6, 7) AS is_weekend
FROM days;
