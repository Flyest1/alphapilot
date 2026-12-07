"""Real permission tests in a newly created, disposable loopback PostgreSQL database.

Opt in with DATABASE_ACCESS_TEST_PSQL (path to psql). Only 127.0.0.1:55439 and
ledger_test are used; no app .env or operating credentials are loaded. The test
database is retained for inspection locally and discarded with the CI service.
"""

import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4

import pytest

PSQL = os.environ.get("DATABASE_ACCESS_TEST_PSQL")
pytestmark = pytest.mark.skipif(not PSQL, reason="Disposable local PostgreSQL not configured")
MIGRATIONS = Path(__file__).resolve().parents[2] / "app/db/migrations"


def query(database, statement, *, success=True):
    result = subprocess.run(
        [
            PSQL,
            "-X",
            "-qAt",
            "-h",
            "127.0.0.1",
            "-p",
            "55439",
            "-U",
            "ledger_test",
            "-d",
            database,
            "-v",
            "ON_ERROR_STOP=1",
        ],
        input=statement,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
    )
    if success:
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()
    assert result.returncode != 0, "Expected SQL to be denied"
    assert "permission denied" in result.stderr, result.stderr
    return result.stderr


def snapshot(database):
    tables = query(
        database,
        "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename",
    ).splitlines()
    return {
        table: query(
            database,
            f"SELECT md5(coalesce(string_agg(to_jsonb(t)::text, '' "
            f"ORDER BY to_jsonb(t)::text), '')) FROM public.{table} t",
        )
        for table in tables
    }


@pytest.fixture(scope="module")
def database():
    # Roles are cluster-scoped; reuse only on this explicit disposable test endpoint.
    query(
        "postgres",
        """
        DO $$ BEGIN
          IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='postgres') THEN
            CREATE ROLE postgres NOLOGIN BYPASSRLS;
          END IF;
          IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='anon') THEN
            CREATE ROLE anon NOLOGIN;
          END IF;
          IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='authenticated') THEN
            CREATE ROLE authenticated NOLOGIN;
          END IF;
          IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='service_role') THEN
            CREATE ROLE service_role NOLOGIN BYPASSRLS;
          END IF;
        END $$;
        """,
    )
    name = "alphapilot_access_test_" + uuid4().hex
    query("postgres", f"CREATE DATABASE {name} OWNER postgres")
    query(
        name,
        """
        SET ROLE postgres;
        GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES
          TO anon, authenticated, service_role;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES
          TO anon, authenticated, service_role;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON FUNCTIONS
          TO anon, authenticated, service_role;
        """,
    )
    for migration in sorted(MIGRATIONS.glob("*.sql")):
        if int(migration.name[:3]) < 28:
            query(name, "SET ROLE postgres;\n" + migration.read_text(encoding="utf-8"))
    query(
        name,
        """
        SET ROLE service_role;
        INSERT INTO public.assets(market,ticker,name,quantity,avg_price)
          VALUES('KR','SYNTHETIC','permission fixture',1,100);
        """,
    )
    assert query(name, "SET ROLE anon; SELECT count(*) FROM public.assets") == "1"
    before = snapshot(name)
    migration = (MIGRATIONS / "028_restrict_public_database_access.sql").read_text(encoding="utf-8")
    # Applying twice also verifies idempotency without modifying source rows.
    query(name, "SET ROLE postgres;\n" + migration)
    query(name, "SET ROLE postgres;\n" + migration)
    assert snapshot(name) == before
    return name


@pytest.mark.parametrize("role", ["anon", "authenticated"])
@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM public.assets",
        "INSERT INTO public.assets(market,ticker,name,quantity,avg_price) "
        "VALUES('KR','DENIED','denied',1,1)",
        "UPDATE public.assets SET quantity=2",
        "DELETE FROM public.assets",
        "TRUNCATE public.assets",
        "SELECT public.ledger_read_account('nonexistent')",
        "SELECT public.reconcile_toss_holdings('nonexistent',now(),'[]'::jsonb)",
        "CREATE TABLE public.denied_table(id int)",
    ],
)
def test_clients_cannot_read_write_or_call_rpc(database, role, statement):
    query(database, f"BEGIN; SET LOCAL ROLE {role}; {statement}; ROLLBACK;", success=False)


def test_all_tables_and_functions_are_server_only(database):
    result = json.loads(
        query(
            database,
            """
            SELECT json_build_object(
              'table_count', (SELECT count(*) FROM pg_tables WHERE schemaname='public'),
              'unsafe_tables', (SELECT count(*) FROM pg_class c
                WHERE c.relnamespace='public'::regnamespace AND c.relkind='r'
                AND (NOT c.relrowsecurity
                  OR has_table_privilege('anon', c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')
                  OR has_table_privilege('authenticated', c.oid,
                    'SELECT,INSERT,UPDATE,DELETE,TRUNCATE'))),
              'unsafe_functions', (SELECT count(*) FROM pg_proc p
                WHERE p.pronamespace='public'::regnamespace
                AND (has_function_privilege('anon', p.oid, 'EXECUTE')
                  OR has_function_privilege('authenticated', p.oid, 'EXECUTE'))),
              'mutable_paths', (SELECT count(*) FROM pg_proc p
                WHERE p.pronamespace='public'::regnamespace AND p.proconfig IS NULL));
            """,
        )
    )
    assert result == {
        "table_count": 29,
        "unsafe_tables": 0,
        "unsafe_functions": 0,
        "mutable_paths": 0,
    }


def test_server_crud_and_read_rpc_still_work(database):
    assert (
        query(
            database,
            """
        BEGIN;
        SET LOCAL ROLE service_role;
        INSERT INTO public.assets(market,ticker,name,quantity,avg_price)
          VALUES('US','SERVER','server fixture',1,10);
        UPDATE public.assets SET quantity=2 WHERE ticker='SERVER';
        SELECT quantity FROM public.assets WHERE ticker='SERVER';
        DELETE FROM public.assets WHERE ticker='SERVER';
        SELECT jsonb_array_length(public.ledger_read_review_state('nonexistent')->'reviews');
        ROLLBACK;
        """,
        )
        == "2\n0"
    )
    assert (
        query(
            database,
            """
        SELECT count(*) FROM pg_tables t WHERE schemaname='public'
          AND NOT has_table_privilege('service_role',
            format('%I.%I', schemaname, tablename), 'SELECT');
        """,
        )
        == "0"
    )


def test_ledger_mutation_privileges_remain_denied(database):
    assert (
        query(
            database,
            """
        SELECT count(*) FROM pg_tables t WHERE schemaname='public'
          AND tablename LIKE 'ledger_%'
          AND has_table_privilege('service_role',
            format('%I.%I', schemaname, tablename), 'UPDATE,DELETE,TRUNCATE');
        """,
        )
        == "0"
    )
    query(database, "SET ROLE service_role; DELETE FROM public.ledger_accounts", success=False)


def test_new_postgres_owned_objects_do_not_reopen_access(database):
    assert (
        query(
            database,
            """
        BEGIN;
        SET LOCAL ROLE postgres;
        CREATE TABLE public.future_private(id int);
        CREATE SEQUENCE public.future_private_seq;
        CREATE FUNCTION public.future_private_fn() RETURNS int
          LANGUAGE sql AS 'SELECT 1';
        SELECT has_table_privilege('anon','public.future_private','SELECT')
          OR has_table_privilege('authenticated','public.future_private','INSERT')
          OR has_sequence_privilege('anon','public.future_private_seq','USAGE')
          OR has_function_privilege('anon','public.future_private_fn()','EXECUTE')
          OR has_function_privilege('authenticated','public.future_private_fn()','EXECUTE');
        SELECT has_table_privilege('service_role','public.future_private','SELECT')
          AND has_function_privilege('service_role','public.future_private_fn()','EXECUTE');
        ROLLBACK;
        """,
        )
        == "f\nt"
    )


def test_rls_still_denies_rows_if_select_is_accidentally_granted(database):
    assert (
        query(
            database,
            """
        BEGIN;
        GRANT SELECT ON public.assets TO anon;
        SET LOCAL ROLE anon;
        SELECT count(*) FROM public.assets;
        ROLLBACK;
        """,
        )
        == "0"
    )


def test_server_toss_reconciliation_preserves_manual_asset(database):
    assert (
        query(
            database,
            """
        BEGIN;
        SET LOCAL ROLE service_role;
        SELECT public.reconcile_toss_holdings('local-fixture',now(),
          '[{"market":"CASH","ticker":"KRW","name":"fixture cash",
             "external_asset_key":"CASH:KRW","quantity":100,"avg_price":1,"currency":"KRW",
             "external_payload":{}},
            {"market":"CASH","ticker":"USD","name":"fixture cash",
             "external_asset_key":"CASH:USD","quantity":10,"avg_price":1,"currency":"USD",
             "external_payload":{}}]'
        )->>'created_count';
        SELECT count(*) FROM public.assets WHERE ticker='SYNTHETIC';
        ROLLBACK;
        """,
        )
        == "2\n1"
    )


def test_signal_triggers_keep_validation_and_ignore_temp_table_shadowing(database):
    query(
        database,
        """
        BEGIN;
        SET LOCAL ROLE service_role;
        CREATE TEMP TABLE signal_model_versions AS SELECT * FROM public.signal_model_versions
          WHERE false;
        CREATE TEMP TABLE signal_model_assignments AS SELECT * FROM public.signal_model_assignments
          WHERE false;
        CREATE TEMP TABLE signal_model_evaluation_runs AS
          SELECT * FROM public.signal_model_evaluation_runs WHERE false;
        DO $$
        DECLARE
          champion public.signal_model_versions%ROWTYPE;
          challenger_id uuid;
          run_id uuid;
          report_id uuid;
        BEGIN
          SELECT * INTO champion FROM public.signal_model_versions WHERE version='v1';
          INSERT INTO public.signal_model_versions(model_key,version,config,config_sha256)
            VALUES('local-test','v2','{}',repeat('a',64)) RETURNING id INTO challenger_id;
          INSERT INTO public.signal_model_evaluation_runs(
            champion_model_version_id,challenger_model_version_id,
            champion_config_sha256,challenger_config_sha256,report_type,trigger_type,
            decision_at,started_at,ends_at,input_snapshot,input_sha256)
            VALUES(champion.id,challenger_id,champion.config_sha256,repeat('a',64),
              'domestic','scheduled',now(),now(),now()+interval '12 weeks','{}',repeat('b',64))
            RETURNING id INTO run_id;
          INSERT INTO public.signal_model_evaluation_observations(
            evaluation_run_id,model_version_id,arm,observation_key,observed_at,
            market,ticker,action,horizon)
            VALUES(run_id,champion.id,'champion','fixture',now(),'KR','TEST','WATCH','medium');
          INSERT INTO public.reports(report_type,title,content)
            VALUES('domestic','local fixture','{}') RETURNING id INTO report_id;
          INSERT INTO public.signal_model_report_links(
            report_id,generation_source,is_official_sample,champion_assignment_id,
            champion_version_id,report_inputs_snapshot,input_sha256)
            SELECT report_id,'manual',false,id,champion.id,'{}',repeat('c',64)
            FROM public.signal_model_assignments WHERE role='champion' AND ended_at IS NULL;
          BEGIN
            UPDATE public.signal_model_versions SET version='changed' WHERE id=champion.id;
            RAISE EXCEPTION 'immutable trigger did not reject update';
          EXCEPTION WHEN raise_exception THEN
            IF SQLERRM <> 'signal_model_versions are immutable' THEN RAISE; END IF;
          END;
          BEGIN
            UPDATE public.signal_model_evaluation_runs SET champion_config_sha256=repeat('d',64)
              WHERE id=run_id;
            RAISE EXCEPTION 'hash trigger did not reject update';
          EXCEPTION WHEN raise_exception THEN
            IF SQLERRM <> 'evaluation run config hashes do not match model versions'
              THEN RAISE; END IF;
          END;
        END $$;
        ROLLBACK;
        """,
    )


def test_dashboard_reads_keep_history_window_and_legacy_returns(database):
    # The dashboard previously searched only the newest 500 rows, even for older reports.
    report_id, other_id, strategy_id = (str(uuid4()) for _ in range(3))
    migrate = (MIGRATIONS / "029_dashboard_history_reads.sql").read_text(encoding="utf-8")
    query(database, "SET ROLE postgres;\n" + migrate)
    for role in ("anon", "authenticated"):
        query(
            database,
            f"SET ROLE {role}; SELECT * FROM public.dashboard_recent_hits()",
            success=False,
        )
        query(
            database,
            f"SET ROLE {role}; SELECT * FROM public.dashboard_report_returns('{report_id}')",
            success=False,
        )
    result = query(
        database,
        f"""
        BEGIN;
        SET ROLE service_role;
        INSERT INTO reports(id,report_type,title,content) VALUES
          ('{report_id}','domestic','demo','{{"asset_strategies":[{{"ticker":"A","action":"BUY"}},{{"ticker":"B","action":"BUY"}}]}}');
        INSERT INTO reports(id,report_type,title,content)
          VALUES ('{other_id}','global','other','{{}}');
        INSERT INTO strategies(id,report_id,ticker,action)
          VALUES ('{strategy_id}','{other_id}','A','BUY');
        INSERT INTO performance_logs(strategy_id,ticker,action,created_at,return_after_5d)
          VALUES ('{strategy_id}','A','BUY',now()+interval '1 second',50);
        INSERT INTO performance_logs(ticker,action,created_at,return_after_5d)
          VALUES ('B','BUY',now()-interval '2 days',90), ('A','BUY',now(),0);
        INSERT INTO performance_logs(ticker,action,created_at)
          SELECT 'unused','BUY',now()-interval '1 day' FROM generate_series(1,499);
        INSERT INTO recommendation_cycles(report_type,ticker,action,status,created_at,closed_at)
          VALUES ('global','outside','BUY','hit_stop',now()-interval '20 days',now()),
                 ('global','recent','BUY','hit_target',now(),now()-interval '7 days'),
                 ('global','expired','BUY','hit_stop',now(),now()-interval '8 days');
        INSERT INTO recommendation_cycles(report_type,ticker,action,created_at)
          SELECT 'global','unused','BUY',now()-interval '1 day' FROM generate_series(1,498);
        SELECT ticker || ':' || return_after_5d FROM public.dashboard_report_returns('{report_id}');
        SELECT ticker FROM public.dashboard_recent_hits();
        ROLLBACK;
    """,
    )
    assert result.splitlines() == ["A:0", "recent"]


def test_portfolio_close_projection_preserves_order_and_limits_access(database):
    migration = (MIGRATIONS / "030_portfolio_close_frame.sql").read_text(encoding="utf-8")
    query(database, "SET ROLE postgres;\n" + migration)
    for role in ("anon", "authenticated"):
        query(
            database,
            f"SET ROLE {role}; SELECT public.portfolio_close_frame("
            "ROW('test', '{}'::jsonb, now())::public.market_data_cache)",
            success=False,
        )

    dates = [f"2026-06-01T00:00:{i:02}.000Z" for i in range(42)]
    frame = {
        "columns": ["volume", "close"],
        "index": dates,
        "data": [[50, i / 7] for i in range(42)],
    }

    def project(encoded):
        payload = json.dumps({"frame": encoded})
        return query(
            database,
            "SET ROLE service_role; SELECT public.portfolio_close_frame("
            f"ROW('test', '{payload}'::jsonb, now())::public.market_data_cache)",
        )

    result = json.loads(project(json.dumps(frame)))
    assert result == {
        "columns": ["close"],
        "index": dates[-35:],
        "data": [[i / 7] for i in range(7, 42)],
    }
    epoch_frame = json.dumps({**frame, "index": list(range(42))})
    assert project(epoch_frame) == epoch_frame
    assert project("invalid cache frame") == "invalid cache frame"


def test_portfolio_overview_uses_latest_report_and_one_settings_row(database):
    migration = (MIGRATIONS / "031_portfolio_overview_inputs.sql").read_text(encoding="utf-8")
    query(database, "SET ROLE postgres;\n" + migration)
    for role in ("anon", "authenticated"):
        query(
            database,
            f"SET ROLE {role}; SELECT * FROM public.portfolio_overview_inputs()",
            success=False,
        )

    statements = """
        BEGIN;
        SET LOCAL ROLE postgres;
        DELETE FROM public.settings;
        DELETE FROM public.reports;
        SET LOCAL ROLE service_role;
        SELECT settings_row IS NULL AND latest_summary IS NULL AND
               asset_rows->0->>'ticker' = 'SYNTHETIC' FROM public.portfolio_overview_inputs();
        INSERT INTO public.reports(id,report_type,title,summary,content,created_at) VALUES
          ('00000000-0000-0000-0000-000000000001','global','a','older','{}',now()),
          ('00000000-0000-0000-0000-000000000002','global','b','',
           '{"market_summary":{"summary":"fallback"}}',now());
        SELECT latest_summary FROM public.portfolio_overview_inputs();
        UPDATE public.reports SET summary='saved' WHERE title='b';
        SELECT latest_summary FROM public.portfolio_overview_inputs();
        ROLLBACK;
    """
    assert query(database, statements).splitlines() == ["t", "fallback", "saved"]


def test_daily_closes_match_last_two_history_rows_with_legacy_fallback(database):
    for file in ["030_portfolio_close_frame.sql", "032_portfolio_daily_closes.sql"]:
        query(database, "SET ROLE postgres;\n" + (MIGRATIONS / file).read_text())
    for role in ["anon", "authenticated"]:
        query(
            database,
            f"SET ROLE {role}; SELECT public.portfolio_daily_close_frame("
            "ROW('key','{}'::jsonb,now())::public.market_data_cache)",
            success=False,
        )
    months = [f"2026-06-01T00:00:{i:02}.000Z" for i in range(40)]
    for dates in [months, months[:1], list(range(40))]:
        encoded = json.dumps(
            {
                "columns": ["volume", "close"],
                "data": [[1, i / 7] for i in range(len(dates))],
                "index": dates,
            }
        )
        rows = json.loads(
            query(
                database,
                "SET ROLE service_role; SELECT json_build_array(portfolio_daily_close_frame(m), "
                "portfolio_close_frame(m)) FROM (SELECT ROW('key',"
                f"'{json.dumps({'frame': encoded})}'::jsonb,now())"
                "::public.market_data_cache AS m) s",
            )
        )
        daily, history = map(json.loads, rows)
        if dates == list(range(40)):
            assert daily == history == json.loads(encoded)
        else:
            assert daily["columns"] == history["columns"] == ["close"]
            assert daily["index"] == history["index"][-2:] == dates[-2:]
            assert daily["data"] == history["data"][-2:]


def test_portfolio_overview_history_is_server_only_and_bounds_chart_rows(database):
    for file in ["031_portfolio_overview_inputs.sql", "033_portfolio_overview_history.sql"]:
        query(database, "SET ROLE postgres;\n" + (MIGRATIONS / file).read_text())
    for role in ("anon", "authenticated"):
        query(
            database,
            f"SET ROLE {role}; SELECT * FROM public.portfolio_overview_history()",
            success=False,
        )
    rows = json.loads(
        query(
            database,
            """
        BEGIN;
        SET LOCAL ROLE service_role;
        DELETE FROM public.portfolio_snapshots;
        INSERT INTO public.portfolio_snapshots(report_type, total_market_value, created_at)
            SELECT 'global', i, now() + i * interval '1 minute' FROM generate_series(1,95) i;
        SELECT snapshots FROM public.portfolio_overview_history();
        ROLLBACK;
    """,
        )
    )
    assert [r["total_market_value"] for r in rows] == list(range(95, 5, -1))
    assert set(rows[0]) == {"snapshot_date", "created_at", "report_type", "total_market_value"}


def test_cold_overview_reads_held_daily_closes_for_requested_date(database):
    for name in [
        "031_portfolio_overview_inputs",
        "032_portfolio_daily_closes",
        "033_portfolio_overview_history",
        "034_portfolio_overview_daily_prices",
    ]:
        query(database, "SET ROLE postgres;\n" + (MIGRATIONS / (name + ".sql")).read_text())
    for role in ("anon", "authenticated"):
        query(
            database,
            f"SET ROLE {role}; SELECT * FROM public.portfolio_overview_daily_prices(current_date)",
            success=False,
        )
    result = json.loads(
        query(
            database,
            """
        BEGIN;
        SET LOCAL ROLE service_role;
        DELETE FROM public.portfolio_snapshots;
        INSERT INTO public.assets(market,ticker,name,quantity,avg_price) VALUES
          ('ETF','069500.KS','held',1,1), ('US','BRK.B','held',2,1), ('US','OLD','closed',0,1);
        INSERT INTO public.market_data_cache(cache_key,payload)
          SELECT k, jsonb_build_object(
            'frame', '{"columns":["close"],"index":[
                "2026-12-01T00:00","2026-12-02T00:00","2026-12-03T00:00"],"data":[[1],[2],[3]]}',
            'current_price',3,'price_lineage','private')
          FROM unnest(ARRAY['ETF:069500:180:2:2026-12-07','US:BRK-B:180:2:2026-12-07',
                            'US:OLD:180:2:2026-12-07','US:BRK-B:180:2:2026-12-06']) k;
        CREATE TEMP TABLE no_history AS
          SELECT price_rows FROM public.portfolio_overview_daily_prices('2026-12-07');
        INSERT INTO public.portfolio_snapshots(report_type,total_market_value)
          VALUES ('global',1),('domestic',2);
        SELECT jsonb_build_array((SELECT price_rows FROM no_history), price_rows)
          FROM public.portfolio_overview_daily_prices('2026-12-07');
        ROLLBACK;
    """,
        )
    )
    assert result[0] is None
    assert {r["cache_key"] for r in result[1]} == {
        "ETF:069500:180:2:2026-12-07",
        "US:BRK-B:180:2:2026-12-07",
    }
    for row in result[1]:
        assert "price_lineage" not in row and row["current_price"] == 3
        assert json.loads(row["frame"])["data"] == [[2], [3]]


def test_buy_scorecard_reads_original_report_not_latest_cycle_pointer(database):
    migration = (MIGRATIONS / "035_buy_scorecard_evidence.sql").read_text()
    query(database, "SET ROLE postgres;\n" + migration)
    for role in ("anon", "authenticated"):
        query(
            database,
            f"SET ROLE {role}; SELECT * FROM public.buy_scorecard_evidence()",
            success=False,
        )
    fixture = """
        SET ROLE service_role;
        INSERT INTO reports(id,report_type,title,content) VALUES
          ('00000000-0000-4000-8000-000000000035','global','original','{}'),
          ('00000000-0000-4000-8000-000000000036','global','later','{}');
        INSERT INTO strategies(id,report_id,ticker,action,buy_range_low,buy_range_high) VALUES
          ('00000000-0000-4000-8000-000000000037','00000000-0000-4000-8000-000000000035',
           'TEST','BUY',95,105);
        INSERT INTO notifications(event_key,event_type,title,message,report_id)
          VALUES ('report_completed:00000000-0000-4000-8000-000000000035','report_completed',
                  'test','test','00000000-0000-4000-8000-000000000035');
        INSERT INTO recommendation_cycles(report_type,ticker,action,status,report_id,metadata)
          VALUES ('global','TEST','BUY','active','00000000-0000-4000-8000-000000000036',
            '{"original_decision":{"strategy_id":"00000000-0000-4000-8000-000000000037",
              "report_id":"00000000-0000-4000-8000-000000000035","ticker":"TEST","action":"BUY"}}');
        SELECT elem FROM public.buy_scorecard_evidence(), jsonb_array_elements(decisions) elem
          WHERE elem->>'ticker'='TEST';
    """
    row = json.loads(query(database, "BEGIN;" + fixture + "ROLLBACK;"))
    assert row["report_id"].endswith("035") and row["notified_at"]
    assert (row["low"], row["high"]) == (95, 105)
