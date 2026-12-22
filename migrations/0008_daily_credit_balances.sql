ALTER TABLE public.credit_wallets
  ADD COLUMN IF NOT EXISTS daily_balance integer,
  ADD COLUMN IF NOT EXISTS paid_balance integer NOT NULL DEFAULT 0;
UPDATE public.credit_wallets
   SET daily_balance=LEAST(balance,60), paid_balance=GREATEST(balance-60,0)
 WHERE daily_balance IS NULL;
UPDATE public.credit_wallets SET balance=daily_balance+paid_balance;
ALTER TABLE public.credit_wallets ALTER COLUMN daily_balance SET DEFAULT 60;
ALTER TABLE public.credit_wallets ALTER COLUMN daily_balance SET NOT NULL;

ALTER TABLE public.generation_jobs
  ADD COLUMN IF NOT EXISTS daily_debit integer NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS paid_debit integer NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS credit_day date NOT NULL DEFAULT ((now() AT TIME ZONE 'UTC')::date);

CREATE OR REPLACE FUNCTION public.credit_state()
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=public AS $$
DECLARE w public.credit_wallets; admin boolean; today date := (now() AT TIME ZONE 'UTC')::date;
BEGIN
  IF auth.uid() IS NULL THEN RAISE EXCEPTION 'Authentication required'; END IF;
  admin=public.has_role(auth.uid(),'admin');
  INSERT INTO public.credit_wallets(user_id) VALUES(auth.uid()) ON CONFLICT DO NOTHING;
  SELECT * INTO w FROM public.credit_wallets WHERE user_id=auth.uid() FOR UPDATE;
  IF w.renewed_on<today THEN
    UPDATE public.credit_wallets
       SET daily_balance=60,balance=paid_balance+60,renewed_on=today
     WHERE user_id=auth.uid() RETURNING * INTO w;
  END IF;
  RETURN jsonb_build_object(
    'unlimited',admin,'balance',w.balance,'dailyBalance',w.daily_balance,
    'paidBalance',w.paid_balance,'renewedOn',w.renewed_on,'nextRenewal',w.renewed_on+1
  );
END $$;

CREATE OR REPLACE FUNCTION public.reserve_generation(_project_id uuid,_request_key uuid,_generator_id text,_prompt text,_parameters jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=public AS $$
DECLARE g public.generator_configs; j public.generation_jobs; w public.credit_wallets;
        amount integer; daily_amount integer; paid_amount integer; admin boolean;
BEGIN
  IF auth.uid() IS NULL THEN RAISE EXCEPTION 'Authentication required'; END IF;
  PERFORM public.credit_state();
  SELECT * INTO w FROM public.credit_wallets WHERE user_id=auth.uid() FOR UPDATE;
  SELECT * INTO j FROM public.generation_jobs WHERE user_id=auth.uid() AND request_key=_request_key;
  IF FOUND THEN RETURN to_jsonb(j)||jsonb_build_object('fresh',false); END IF;
  IF _project_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM public.projects WHERE id=_project_id AND user_id=auth.uid()) THEN RAISE EXCEPTION 'Project inaccessible'; END IF;
  SELECT * INTO g FROM public.generator_configs WHERE id=_generator_id AND enabled=true;
  IF NOT FOUND THEN RAISE EXCEPTION 'Generator not configured'; END IF;
  IF trim(_prompt)='' OR length(_prompt)>12000 THEN RAISE EXCEPTION 'Invalid prompt'; END IF;
  amount=CASE WHEN g.modality='image' THEN CASE WHEN _parameters->>'quality'='Standard' THEN 5 WHEN _parameters->>'quality'='Haute' THEN 12 ELSE NULL END WHEN g.modality='video' THEN 25 ELSE g.credit_cost END;
  IF amount IS NULL THEN RAISE EXCEPTION 'Price not configured'; END IF;
  admin=public.has_role(auth.uid(),'admin');
  IF admin THEN amount=0; END IF;
  IF w.balance<amount THEN RAISE EXCEPTION 'Insufficient credits'; END IF;
  daily_amount=LEAST(amount,w.daily_balance);
  paid_amount=amount-daily_amount;
  UPDATE public.credit_wallets
     SET daily_balance=daily_balance-daily_amount,
         paid_balance=paid_balance-paid_amount,
         balance=balance-amount
   WHERE user_id=auth.uid();
  INSERT INTO public.generation_jobs(user_id,project_id,request_key,generator_id,modality,prompt,parameters,cost,daily_debit,paid_debit,credit_day)
  VALUES(auth.uid(),_project_id,_request_key,g.id,g.modality,trim(_prompt),_parameters,amount,daily_amount,paid_amount,w.renewed_on)
  RETURNING * INTO j;
  RETURN to_jsonb(j)||jsonb_build_object('fresh',true);
END $$;

CREATE OR REPLACE FUNCTION public.fail_generation(_job_id uuid,_error text,_status text DEFAULT 'failed')
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=public AS $$
DECLARE j public.generation_jobs; daily_refund integer;
BEGIN
  IF _status NOT IN ('failed','cancelled','expired') THEN RAISE EXCEPTION 'Invalid terminal status'; END IF;
  SELECT * INTO j FROM public.generation_jobs WHERE id=_job_id FOR UPDATE;
  IF NOT FOUND OR j.status IN ('completed','failed','cancelled','expired') THEN RETURN; END IF;
  daily_refund=CASE WHEN EXISTS(SELECT 1 FROM public.credit_wallets WHERE user_id=j.user_id AND renewed_on=j.credit_day) THEN j.daily_debit ELSE 0 END;
  IF NOT j.refunded AND j.cost>0 THEN
    UPDATE public.credit_wallets
       SET daily_balance=LEAST(60,daily_balance+daily_refund),
           paid_balance=paid_balance+j.paid_debit,
           balance=balance+daily_refund+j.paid_debit
     WHERE user_id=j.user_id;
  END IF;
  UPDATE public.generation_jobs SET status=_status,error=left(_error,1000),refunded=true,updated_at=now() WHERE id=j.id;
  INSERT INTO public.notifications(user_id,job_id,message) VALUES(j.user_id,j.id,'Génération échouée : réservation libérée.') ON CONFLICT(job_id) DO NOTHING;
END $$;

CREATE OR REPLACE FUNCTION public.complete_credit_purchase(_payment_ref text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=public AS $$
DECLARE p public.credit_purchases;
BEGIN
  UPDATE public.credit_purchases SET status='completed',completed_at=now()
   WHERE payment_ref=_payment_ref AND status='pending' RETURNING * INTO p;
  IF NOT FOUND THEN RETURN false; END IF;
  INSERT INTO public.credit_wallets(user_id) VALUES(p.user_id) ON CONFLICT DO NOTHING;
  UPDATE public.credit_wallets
     SET paid_balance=paid_balance+p.credits,balance=balance+p.credits
   WHERE user_id=p.user_id;
  RETURN true;
END $$;

REVOKE ALL ON FUNCTION public.credit_state() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.credit_state() TO authenticated;
REVOKE ALL ON FUNCTION public.reserve_generation(uuid,uuid,text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.reserve_generation(uuid,uuid,text,text,jsonb) TO authenticated;
REVOKE ALL ON FUNCTION public.fail_generation(uuid,text,text) FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.fail_generation(uuid,text,text) TO service_role;
REVOKE ALL ON FUNCTION public.complete_credit_purchase(text) FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.complete_credit_purchase(text) TO service_role;
