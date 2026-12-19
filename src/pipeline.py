from __future__ import annotations

import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict

from src import extract, load, quality_checks, transform
from src.config import SQL_DIR, ConfigError, Settings, load_settings
from src.export import export_marts
from src.logging_setup import bind_context, configure_logging, get_logger

log = get_logger("pipeline")

KEY_COLUMNS = ("id", "date", "client_id", "card_id", "amount", "mcc")


class StepTimer:
    def __init__(self) -> None:
        self.seconds: dict[str, float] = {}

    @contextmanager
    def step(self, name: str) -> Iterator[None]:
        start = time.perf_counter()
        log.info("step_started", extra={"step": name})
        try:
            yield
        finally:
            elapsed = time.perf_counter() - start
            self.seconds[name] = self.seconds.get(name, 0.0) + elapsed
            log.info("step_finished", extra={"step": name, "seconds": round(elapsed, 2)})


def run(settings: Settings) -> int:
    timer = StepTimer()
    counters = {"rows_read": 0, "rows_loaded": 0, "rows_rejected": 0, "rows_duplicated": 0, "labels_loaded": 0}
    rules = settings.rules
    txn_rules = transform.TransactionRules(
        max_abs_amount=rules.max_abs_amount, min_date=rules.min_date, max_date=rules.max_date
    )

    conn = load.connect(settings.db)
    with timer.step("schema"):
        load.apply_sql_file(conn, SQL_DIR / "01_schema.sql")

    source = extract.resolve_source(settings.source)
    run_id = load.start_run(
        conn,
        source.description,
        {"rules": asdict(rules), "source_mode": settings.source.mode, "export_targets": settings.export.targets},
    )
    bind_context(run_id=run_id)
    log.info("run_started", extra={"source": source.description, "max_rows": rules.max_rows})

    try:
        with timer.step("reset_raw"):
            load.truncate_raw(conn)

        with timer.step("dimensions"):
            mcc = transform.clean_mcc_codes(extract.read_mcc_codes(source))
            cards = transform.clean_cards(extract.read_csv_member(source, extract.CARDS_FILE))
            users = transform.clean_users(extract.read_csv_member(source, extract.USERS_FILE))
            log.info(
                "dimensions_loaded",
                extra={
                    "mcc": load.load_mcc_codes(conn, mcc),
                    "cards": load.load_cards(conn, cards),
                    "users": load.load_users(conn, users),
                },
            )

        with timer.step("fraud_labels"):
            for chunk in extract.iter_fraud_labels(source, rules.chunk_size * 2):
                counters["labels_loaded"] += load.load_fraud_labels(conn, transform.clean_fraud_labels(chunk))
            log.info("labels_loaded", extra={"rows": counters["labels_loaded"]})

        accumulator = transform.AmountAccumulator()
        null_counts = dict.fromkeys(KEY_COLUMNS, 0)
        cross_chunk_total = 0
        with timer.step("transactions"):
            for index, chunk in enumerate(extract.iter_transactions(source, rules.chunk_size, rules.max_rows), 1):
                for column, nulls in quality_checks.summarize_nulls(chunk, KEY_COLUMNS).items():
                    null_counts[column] += nulls
                batch = transform.clean_transactions(chunk, txn_rules)
                inserted = load.load_transactions(conn, batch.clean)
                load.load_rejected(conn, batch.rejected, run_id)
                cross_chunk_duplicates = len(batch.clean) - inserted
                cross_chunk_total += cross_chunk_duplicates
                counters["rows_read"] += batch.total
                counters["rows_loaded"] += inserted
                counters["rows_rejected"] += len(batch.rejected)
                counters["rows_duplicated"] += batch.duplicates + cross_chunk_duplicates
                accumulator.add(batch.clean)
                log.info(
                    "chunk_processed",
                    extra={
                        "chunk": index,
                        "read": batch.total,
                        "loaded": inserted,
                        "rejected": len(batch.rejected),
                        "duplicates": batch.duplicates + cross_chunk_duplicates,
                        "total_loaded": counters["rows_loaded"],
                    },
                )

        with timer.step("outlier_profile"):
            amounts = accumulator.to_frame()
            if cross_chunk_total:
                amounts = load.fetch_frame(conn, "SELECT mcc, amount::double AS amount FROM raw.transactions")
            profile = transform.build_amount_profile(amounts, rules.iqr_k)
            load.load_amount_profile(conn, profile, run_id, rules.iqr_k, rules.z_threshold)
            expected_outliers = int(
                transform.flag_outliers(amounts, profile, rules.z_threshold)["is_outlier_iqr"].sum()
            )
            del amounts

        with timer.step("marts"):
            load.apply_sql_file(conn, SQL_DIR / "02_marts.sql")

        with timer.step("quality_checks"):
            labeled = int(load.scalar(conn, "SELECT count(*) FROM core.fact_transactions WHERE is_labeled") or 0)
            observed_outliers = int(
                load.scalar(conn, "SELECT count(*) FROM core.fact_transactions WHERE is_outlier_iqr") or 0
            )
            results = [
                quality_checks.check_min_rows(counters["rows_loaded"]),
                quality_checks.check_reject_rate(
                    counters["rows_read"], counters["rows_rejected"], rules.max_reject_rate
                ),
                quality_checks.check_duplicate_rate(
                    counters["rows_read"], counters["rows_duplicated"], rules.max_duplicate_rate
                ),
                *quality_checks.check_null_counts(null_counts, counters["rows_read"], rules.max_reject_rate),
                quality_checks.check_label_coverage(labeled, counters["rows_loaded"], rules.min_label_coverage),
                quality_checks.check_outlier_reconciliation(expected_outliers, observed_outliers),
                *quality_checks.run_database_checks(conn, counters["rows_loaded"]),
            ]
            load.record_quality_results(conn, run_id, results)
            for result in results:
                log.log(
                    20 if result.passed else (40 if result.severity == "error" else 30),
                    "quality_check",
                    extra={"check": result.name, "passed": result.passed, "observed": result.observed},
                )

        blocking = quality_checks.has_blocking_failure(results)
        status = "failed_quality" if blocking and rules.fail_on_quality_error else "success"
        load.finish_run(conn, run_id, status, counters, timer.seconds)

        with timer.step("export"):
            summary = export_marts(conn, settings.export, settings.marts, run_id)
        load.finish_run(conn, run_id, status, counters, timer.seconds)

        log.info("run_finished", extra={"status": status, **counters, "exports": summary})
        return 1 if status == "failed_quality" else 0
    except Exception as exc:
        log.exception("run_failed")
        load.finish_run(conn, run_id, "failed", counters, timer.seconds, str(exc)[:2000])
        return 1
    finally:
        conn.close()


def main() -> int:
    try:
        settings = load_settings()
    except ConfigError as exc:
        configure_logging("INFO")
        log.error("config_error", extra={"error": str(exc)})
        return 2
    configure_logging(settings.log_level)
    try:
        return run(settings)
    except (extract.SourceError, RuntimeError) as exc:
        log.error("pipeline_aborted", extra={"error": str(exc)})
        return 1


if __name__ == "__main__":
    sys.exit(main())
