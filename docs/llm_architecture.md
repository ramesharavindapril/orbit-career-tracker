# Orbit Dual LLM Architecture

## 1. Adding a Model or Provider
1. Edit `config/models.yaml` and add the model under `models:` with `provider`, `model_id`, `context_limit`, `input_price_per_1m`, `output_price_per_1m`, `tier` (`tested` or `experimental`), and `supported_features`.
2. Add the model ID to `allowed_models` in `config/plans.yaml` if hosted users should have access.
3. To add a new vendor, implement `VendorAdapter` (`generate()`, `count_tokens()`) in `src/jarvis/llm/adapters.py` and register it in `src/jarvis/llm/resolver.py`.

## 2. Changing Plan Limits & Circuit Breaker
- Edit `config/plans.yaml` (`hosted_monthly_cost_cap_usd`, `hosted_daily_call_cap`, `per_feature_daily_caps`, `max_calls_per_minute`, `max_calls_per_job`, and `circuit_breaker`).
- `can_use_hosted()` and `LLMClient._pre_execution_guards()` enforce these limits at execution time.

## 3. Enabling Billing Later
- Set `JARVIS_BILLING_ENABLED=true`.
- Replace `NoOpBillingProvider` in `src/jarvis/llm/registry.py` with a payment provider implementation (e.g., Razorpay/Stripe) and add paid plan entries in `config/plans.yaml`.
