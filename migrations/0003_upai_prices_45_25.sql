DO $m$ DECLARE d text; BEGIN
SELECT pg_get_functiondef('public.reserve_generation'::regproc) INTO d;
d := replace(d, $x$CASE WHEN _parameters->>'quality'='Standard' THEN 5 WHEN _parameters->>'quality'='Haute' THEN 12 ELSE NULL END$x$, $x$CASE WHEN _parameters->>'quality' IN ('Standard','Haute') THEN 25 ELSE NULL END$x$);
d := replace(d, $x$WHEN g.modality='video' THEN 25$x$, $x$WHEN g.modality='video' THEN 45$x$);
IF position('THEN 45' in d)=0 OR position('IN (''Standard'',''Haute'') THEN 25' in d)=0 THEN RAISE EXCEPTION 'price patch failed'; END IF;
EXECUTE d; END $m$;