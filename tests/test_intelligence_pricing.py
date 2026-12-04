import unittest
from datetime import datetime, timezone
from decimal import Decimal

from intelligence.pricing import calculate_quote, NUMERIC_FIELDS


class PricingTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 4, tzinfo=timezone.utc)
        self.body = dict.fromkeys(NUMERIC_FIELDS, "0")
        self.body.update(sale_price="200", purchase_price_cny="20",
                         fx_twd_per_cny="4.5", inbound_shipping="10",
                         outbound_shipping="5", packaging="5", fixed_order_fee="2",
                         ad_cost="8", return_reserve="5", other_cost="5",
                         platform_fee_pct="10", payment_fee_pct="2", tax_pct="3",
                         target_margin_pct="20", cost_reference="test fixture",
                         cost_as_of=self.now.isoformat())

    def quote(self, **changes):
        return calculate_quote(dict(self.body, **changes), now=self.now)

    def test_full_cost_and_prices(self):
        q = self.quote()
        self.assertEqual(q["landed_purchase_cost"], "100.00")
        self.assertEqual(q["fixed_cost"], "130.00")
        self.assertEqual(q["variable_fees"], "30.00")
        self.assertEqual(q["total_cost"], "160.00")
        self.assertEqual(q["net_profit"], "40.00")
        self.assertEqual(q["margin_pct"], "20.00")
        self.assertEqual(q["break_even_price"], "153")
        self.assertEqual(q["target_price"], "200")
        self.assertEqual(q["status"], "estimate")
        self.assertEqual(q["recommendation_status"], "unavailable")

    def test_target_recalculates_percentage_fee(self):
        q = self.quote(sale_price="400", target_margin_pct="30")
        self.assertEqual(q["target_price"], "237")
        p = Decimal(q["target_price"])
        self.assertGreaterEqual(p * Decimal(".55"), Decimal("130"))
        self.assertLess((p - 1) * Decimal(".55"), Decimal("130"))

    def test_loss(self):
        self.assertEqual(self.quote(sale_price="100")["net_profit"], "-45.00")

    def test_no_missing_fields(self):
        for field in self.body:
            with self.subTest(field=field):
                b = dict(self.body)
                del b[field]
                with self.assertRaises(ValueError):
                    calculate_quote(b, now=self.now)

    def test_invalid_inputs(self):
        for value in (True, 2.5, None, "NaN", "Infinity", "1e2", "-1", "10000000000"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.quote(ad_cost=value)
        for changes in (dict(sale_price="0"), dict(sale_price="1.001"),
                        dict(fx_twd_per_cny="0"), dict(target_margin_pct="85"),
                        dict(platform_fee_pct="100"), dict(cost_reference=" "),
                        dict(cost_as_of="2026-12-05T00:00:00+00:00"),
                        dict(cost_as_of="2026-12-04T00:00:00")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.quote(**changes)

    def test_zero_cost_explicit(self):
        b = dict.fromkeys(NUMERIC_FIELDS, "0")
        b.update(sale_price="100", fx_twd_per_cny="1",
                 cost_reference="test", cost_as_of=self.now.isoformat())
        q = calculate_quote(b, now=self.now)
        self.assertEqual(q["net_profit"], "100.00")
        self.assertEqual(q["target_price"], "1")

    def test_decimal_precision_and_ceiling(self):
        q = self.quote(purchase_price_cny="0.1", fx_twd_per_cny="0.2",
                       inbound_shipping="0.1")
        self.assertEqual(q["landed_purchase_cost"], "0.12")
        self.assertEqual(q["fixed_cost"], "30.12")
        self.assertEqual(q["target_price"], "47")
