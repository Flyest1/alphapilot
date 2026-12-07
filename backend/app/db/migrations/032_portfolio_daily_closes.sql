BEGIN;

-- Both projections use the cache writer's positional closing prices and preserve legacy frames.
CREATE OR REPLACE FUNCTION public.portfolio_close_tail(encoded text, bars_requested integer)
RETURNS text LANGUAGE plpgsql IMMUTABLE STRICT SECURITY INVOKER SET search_path = pg_catalog AS $$
DECLARE
    frame jsonb;
    bar_count integer;
    close_column integer;
BEGIN
    frame := encoded::jsonb;
    IF jsonb_typeof(frame->'columns') IS DISTINCT FROM 'array'
        OR jsonb_typeof(frame->'index') IS DISTINCT FROM 'array'
        OR jsonb_typeof(frame->'data') IS DISTINCT FROM 'array' THEN
        RETURN encoded;
    END IF;
    bar_count := jsonb_array_length(frame->'data');
    -- Leave older timestamp formats to the original reader's epoch-unit inference.
    IF bar_count <> jsonb_array_length(frame->'index')
        OR (frame->'index'->>0) NOT LIKE '____-__-__T%' THEN
        RETURN encoded;
    END IF;
    SELECT position - 1 INTO close_column
    FROM jsonb_array_elements_text(frame->'columns') WITH ORDINALITY AS c(label, position)
    WHERE label = 'close' LIMIT 1;
    IF close_column IS NULL OR bar_count = 0 THEN
        RETURN encoded;
    END IF;
    RETURN (
        SELECT jsonb_build_object(
            'columns', jsonb_build_array('close'),
            'index', jsonb_agg(frame->'index'->i ORDER BY i),
            'data', jsonb_agg(jsonb_build_array(frame->'data'->i->close_column) ORDER BY i)
        )::text
        FROM generate_series(greatest(0, bar_count - bars_requested), bar_count - 1) AS bars(i)
    );
EXCEPTION WHEN invalid_text_representation THEN
    RETURN encoded;
END;
$$;
CREATE OR REPLACE FUNCTION public.portfolio_close_frame(public.market_data_cache)
RETURNS text LANGUAGE sql IMMUTABLE STRICT SECURITY INVOKER SET search_path = '' AS $$
    SELECT public.portfolio_close_tail($1.payload->>'frame', 35);
$$;

CREATE OR REPLACE FUNCTION public.portfolio_daily_close_frame(public.market_data_cache)
RETURNS text LANGUAGE sql IMMUTABLE STRICT SECURITY INVOKER SET search_path = '' AS $$
    SELECT public.portfolio_close_tail($1.payload->>'frame', 2);
$$;

REVOKE ALL ON FUNCTION public.portfolio_close_tail(text, integer) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.portfolio_close_tail(text, integer) TO service_role;
REVOKE ALL ON FUNCTION public.portfolio_close_frame(public.market_data_cache) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.portfolio_close_frame(public.market_data_cache) TO service_role;
REVOKE ALL ON FUNCTION public.portfolio_daily_close_frame(public.market_data_cache) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.portfolio_daily_close_frame(public.market_data_cache) TO service_role;
NOTIFY pgrst, 'reload schema';
COMMIT;
