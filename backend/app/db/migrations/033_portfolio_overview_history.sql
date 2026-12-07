BEGIN;

-- Read the chart inputs with the holdings so the next request can select its close window.
CREATE OR REPLACE FUNCTION public.portfolio_overview_history()
RETURNS TABLE (settings_row jsonb, asset_rows jsonb, latest_summary text, snapshots jsonb)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $$
    SELECT o.*, COALESCE((
        SELECT jsonb_agg(to_jsonb(s) ORDER BY s.created_at DESC)
        FROM (
            SELECT snapshot_date, created_at, report_type, total_market_value
            FROM public.portfolio_snapshots ORDER BY created_at DESC LIMIT 90
        ) AS s
    ), '[]'::jsonb)
    FROM public.portfolio_overview_inputs() AS o
$$;

REVOKE ALL ON FUNCTION public.portfolio_overview_history() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.portfolio_overview_history() TO service_role;
NOTIFY pgrst, 'reload schema';
COMMIT;
