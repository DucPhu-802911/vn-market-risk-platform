-- The scorecard says when an exchange's official non-marginable list sets the ratio to 0. Idempotent; also in schema.sql.
alter table public.margin_risk_scorecard add column if not exists regulatory_ineligible boolean;
alter table public.margin_risk_scorecard add column if not exists model_margin_ratio numeric;
