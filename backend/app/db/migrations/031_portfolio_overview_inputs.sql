BEGIN;

-- Keep the portfolio's three independent reads in one snapshot and one HTTP response.
CREATE OR REPLACE FUNCTION public.portfolio_overview_inputs()
RETURNS TABLE (settings_row jsonb, asset_rows jsonb, latest_summary text)
LANGUAGE sql STABLE SECURITY INVOKER
SET search_path = ''
AS $$
    SELECT
        (SELECT to_jsonb(s) FROM public.settings AS s ORDER BY s.created_at LIMIT 1),
        COALESCE((SELECT jsonb_agg(to_jsonb(a) ORDER BY a.created_at) FROM public.assets AS a),
                 '[]'::jsonb),
        (SELECT COALESCE(NULLIF(r.summary, ''), r.content->'market_summary'->>'summary')
         FROM public.reports AS r ORDER BY r.created_at DESC, r.id DESC LIMIT 1)
$$;

REVOKE ALL ON FUNCTION public.portfolio_overview_inputs() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.portfolio_overview_inputs() TO service_role;
NOTIFY pgrst, 'reload schema';
COMMIT;
