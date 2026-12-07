BEGIN;

-- On a cold dashboard, read the first batch of held daily closes in the overview snapshot.
CREATE OR REPLACE FUNCTION public.portfolio_overview_daily_prices(cache_date date)
RETURNS TABLE (settings_row jsonb, asset_rows jsonb, latest_summary text, snapshots jsonb, price_rows jsonb)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $$
    SELECT o.*, CASE WHEN jsonb_array_length(o.snapshots) >= 2 THEN (
        SELECT COALESCE(jsonb_agg(jsonb_build_object(
            'cache_key', c.cache_key, 'frame', public.portfolio_daily_close_frame(c),
            'current_price', c.payload->'current_price', 'provider', c.payload->'provider',
            'last_trading_date', c.payload->'last_trading_date', 'is_stale', c.payload->'is_stale',
            'data_quality_note', c.payload->'data_quality_note'
        )), '[]'::jsonb)
        FROM (
            SELECT DISTINCT upper(a.market) || ':' ||
                CASE WHEN upper(a.market) = 'KR' OR
                          (upper(a.market) = 'ETF' AND upper(trim(a.ticker)) ~ '\.(KS|KQ)$')
                     THEN regexp_replace(upper(trim(a.ticker)), '\.(KS|KQ)$', '')
                     ELSE replace(upper(trim(a.ticker)), '.', '-') END ||
                ':180:2:' || to_char(cache_date, 'YYYY-MM-DD') AS key
            FROM jsonb_to_recordset(o.asset_rows) AS a(market text, ticker text, quantity numeric)
            WHERE a.quantity > 0 AND upper(a.market) <> 'CASH'
            ORDER BY key LIMIT 64
        ) AS held JOIN public.market_data_cache AS c ON c.cache_key = held.key
    ) END
    FROM public.portfolio_overview_history() AS o
$$;
REVOKE ALL ON FUNCTION public.portfolio_overview_daily_prices(date) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.portfolio_overview_daily_prices(date) TO service_role;
NOTIFY pgrst, 'reload schema';
COMMIT;
