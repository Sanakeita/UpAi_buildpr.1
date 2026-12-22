CREATE TABLE public.credit_purchases (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL,
  amount_usd integer NOT NULL CHECK (amount_usd BETWEEN 5 AND 100 AND amount_usd % 5 = 0),
  credits integer NOT NULL CHECK (credits > 0),
  payment_ref text UNIQUE,
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','completed','failed')),
  created_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz
);
GRANT SELECT ON public.credit_purchases TO authenticated;
GRANT ALL ON public.credit_purchases TO service_role;
ALTER TABLE public.credit_purchases ENABLE ROW LEVEL SECURITY;
CREATE POLICY "Own purchases readable" ON public.credit_purchases FOR SELECT TO authenticated USING (user_id = auth.uid());

CREATE OR REPLACE FUNCTION public.complete_credit_purchase(_payment_ref text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'public' AS $$
DECLARE p public.credit_purchases;
BEGIN
  UPDATE public.credit_purchases SET status='completed', completed_at=now()
   WHERE payment_ref=_payment_ref AND status='pending' RETURNING * INTO p;
  IF NOT FOUND THEN RETURN false; END IF;
  INSERT INTO public.credit_wallets(user_id) VALUES(p.user_id) ON CONFLICT DO NOTHING;
  UPDATE public.credit_wallets SET balance = balance + p.credits WHERE user_id = p.user_id;
  RETURN true;
END $$;
REVOKE ALL ON FUNCTION public.complete_credit_purchase(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.complete_credit_purchase(text) TO service_role;

CREATE OR REPLACE FUNCTION public.credit_state()
 RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'public'
AS $function$ DECLARE w public.credit_wallets; admin boolean; m date := date_trunc('month', now() AT TIME ZONE 'UTC')::date; BEGIN
 IF auth.uid() IS NULL THEN RAISE EXCEPTION 'Authentication required'; END IF;
 admin=public.has_role(auth.uid(),'admin');
 INSERT INTO public.credit_wallets(user_id) VALUES(auth.uid()) ON CONFLICT DO NOTHING;
 SELECT * INTO w FROM public.credit_wallets WHERE user_id=auth.uid() FOR UPDATE;
 IF w.renewed_on < m THEN
   UPDATE public.credit_wallets SET balance=GREATEST(balance,0)+60, renewed_on=m WHERE user_id=auth.uid() RETURNING * INTO w;
 END IF;
 RETURN jsonb_build_object('unlimited',admin,'balance',w.balance,'renewedOn',w.renewed_on,'nextRenewal',(m + interval '1 month')::date);
END $function$;