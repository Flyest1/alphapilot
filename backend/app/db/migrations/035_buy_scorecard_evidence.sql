-- Supply a single consistent, read-only research snapshot to the backend.
BEGIN;
CREATE OR REPLACE FUNCTION public.buy_scorecard_evidence()
RETURNS TABLE(as_of timestamptz, since timestamptz, decisions jsonb, frames jsonb)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $$
WITH cohort AS MATERIALIZED (
    SELECT c.id, c.report_type, c.ticker, c.started_at, c.metadata->'original_decision' AS d
    FROM public.recommendation_cycles c
    WHERE c.action = 'BUY' AND c.started_at BETWEEN now() - interval '90 days' AND now()
), symbols AS (
    SELECT DISTINCT d#>>'{price_lineage,provider_symbol}' AS symbol FROM cohort
    UNION SELECT 'SPY' UNION SELECT '069500'
), cache_keys AS (
    SELECT c.cache_key, split_part(c.cache_key, ':', 2) AS symbol, c.created_at,
           split_part(c.cache_key, ':', 5) AS cache_day
    FROM public.market_data_cache c JOIN symbols s ON s.symbol = split_part(c.cache_key, ':', 2)
    WHERE split_part(c.cache_key, ':', 3) IN ('160','180')
      AND c.created_at <= now()
), latest AS (
    SELECT DISTINCT ON (symbol) symbol, cache_key FROM cache_keys
    ORDER BY symbol, cache_day DESC, created_at DESC, cache_key
), originals AS (
    SELECT q.id, q.report_type, q.ticker, q.started_at, q.d->>'decision_at' AS decision_at,
           q.d->>'report_id' AS report_id, r.created_at AS saved_at, n.created_at AS notified_at,
           s.buy_range_low AS low, s.buy_range_high AS high,
           q.d#>>'{price_lineage,provider_symbol}' AS symbol,
           q.d#>>'{price_lineage,provider}' AS provider,
           anchor.day AS anchor_day, anchor.close AS anchor_close
    FROM cohort q
    LEFT JOIN public.reports r ON r.id::text = q.d->>'report_id' AND r.report_type=q.report_type
    LEFT JOIN public.notifications n ON n.event_key='report_completed:' || r.id::text
        AND n.report_id=r.id AND n.event_type='report_completed'
    LEFT JOIN public.strategies s ON s.report_id=r.id AND s.id::text=q.d->>'strategy_id'
        AND s.action='BUY' AND q.d->>'action'='BUY' AND s.ticker=q.d->>'ticker' AND s.ticker=q.ticker
    -- Compare the previous completed session across the decision and outcome price vintages.
    LEFT JOIN LATERAL (
        SELECT raw.bars->'index'->>-2 AS day, raw.bars->'data'->-2->3 AS close
        FROM (VALUES ('KR'),('US'),('ETF')) AS m(market)
        CROSS JOIN (VALUES ('90'),('160'),('180')) AS b(lookback)
        JOIN public.market_data_cache c ON c.cache_key = concat_ws(':', m.market,
            q.d#>>'{price_lineage,provider_symbol}', b.lookback, '2',
            left(q.d#>>'{price_lineage,observed_at}',10))
        CROSS JOIN LATERAL (SELECT c.payload#>'{price_lineage,raw_daily_bars}' AS bars) raw
        WHERE c.payload#>>'{price_lineage,source_sha256}'=q.d#>>'{price_lineage,source_sha256}'
          AND raw.bars->'columns'->>3 IN ('Close','종가')
        ORDER BY c.cache_key LIMIT 1
    ) anchor ON true
)
SELECT now(), now()-interval '90 days',
    COALESCE((SELECT jsonb_agg(to_jsonb(o) ORDER BY o.started_at,o.id) FROM originals o),'[]'),
    COALESCE((SELECT jsonb_object_agg(l.symbol,jsonb_build_object(
        'cache_key',l.cache_key,'provider',c.payload->'provider',
        'observed_at',c.payload#>'{price_lineage,observed_at}',
        'latest_session',c.payload#>'{price_lineage,latest_session}',
        'bars',c.payload#>'{price_lineage,raw_daily_bars}'))
        FROM latest l JOIN public.market_data_cache c USING (cache_key)), '{}')
$$;
REVOKE ALL ON FUNCTION public.buy_scorecard_evidence() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.buy_scorecard_evidence() TO service_role;
NOTIFY pgrst, 'reload schema';
COMMIT;
