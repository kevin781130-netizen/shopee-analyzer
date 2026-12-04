# Knife 05 — explicit scenario pricing

Single pure Decimal calculation, POST /api/v1/intelligence/quote and form in /ui. No new service, third-party dependency, or database write. All fields required; no inferred costs or live fee rates. Cost reference and timestamp are operator assertions, not external verification.

Per completed order, one unit: F = purchase CNY × FX + inbound shipping + outbound shipping + packaging + fixed fees + ad cost + expected return loss reserve + other costs. r = (platform + payment + tax percentages) / 100, all applied to sale price P. Profit = P × (1 − r) − F; margin = profit / P. Break-even and target prices are ceil(F / (1 − r − target)), minimum 1 TWD. Reject impossible targets. No fee or currency assumptions; zero must be explicit. Display amounts round half-up to cents; target listing price rounds upward to whole TWD. Real platforms may use fee caps, rounding, tiered fees or different tax bases; those are not modeled and must be handled through appropriate cost assumptions or future verified adapters.

Pricing is a scenario only and deliberately not a market recommendation. Existing snapshots unchanged. Costs are not persisted and are not joined to a product yet. No official API connected. Next: historical price and competitor analytics using verified observations only.

Tests: python -m unittest discover -s tests -p 'test_intelligence_*.py' -v
