-- Preserve the existing feed window before matching report returns or recent closes.
BEGIN;

CREATE OR REPLACE FUNCTION public.dashboard_report_returns(p_report_id uuid)
RETURNS TABLE(ticker text, action text, return_after_1d numeric, return_after_5d numeric,
              return_after_20d numeric)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = pg_catalog, public, pg_temp AS $$
    WITH history AS (
        SELECT l.id, l.created_at, l.strategy_id, l.ticker, l.action,
               l.return_after_1d, l.return_after_5d, l.return_after_20d
        FROM public.performance_logs l ORDER BY l.created_at DESC, l.id DESC LIMIT 500
    ), wanted AS (
        SELECT s->>'ticker' AS ticker, s->>'action' AS action
        FROM public.reports r, jsonb_array_elements(r.content->'asset_strategies') s
        WHERE r.id = p_report_id
    )
    SELECT DISTINCT ON (h.ticker, h.action) h.ticker, h.action,
           h.return_after_1d, h.return_after_5d, h.return_after_20d
    FROM history h LEFT JOIN public.strategies s ON s.id = h.strategy_id
    WHERE (s.report_id = p_report_id OR s.report_id IS NULL)
      AND (h.ticker, h.action) IN (SELECT w.ticker, w.action FROM wanted w)
    ORDER BY h.ticker, h.action, h.created_at DESC, h.id DESC;
$$;

CREATE OR REPLACE FUNCTION public.dashboard_recent_hits()
RETURNS TABLE(id uuid, ticker text, status text, closed_at timestamptz)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT h.id, h.ticker, h.status, h.closed_at
    FROM (
        SELECT c.id, c.ticker, c.status, c.closed_at, c.created_at
        FROM public.recommendation_cycles c ORDER BY c.created_at DESC, c.id DESC LIMIT 500
    ) h
    WHERE h.status IN ('hit_target','hit_stop') AND h.closed_at >= now() - interval '168 hours'
    ORDER BY h.closed_at DESC, h.created_at DESC, h.id DESC LIMIT 3;
$$;

REVOKE ALL ON FUNCTION public.dashboard_report_returns(uuid), public.dashboard_recent_hits()
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.dashboard_report_returns(uuid), public.dashboard_recent_hits()
    TO service_role;
NOTIFY pgrst, 'reload schema';
COMMIT;
