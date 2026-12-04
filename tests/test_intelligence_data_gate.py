import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from intelligence.data_gate import assess_snapshot


class DataGateTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 4, tzinfo=timezone.utc)
        self.record = dict(
            market="tw", currency="TWD", product_id="fixture-1", price=Decimal("199.90"),
            source_kind="manual", source_authorized=True, evidence_verified=True,
            source_url="https://example.invalid/product/1", evidence_id="test-fixture",
            is_demo=False, observed_at=self.now, sales_period="30d", sales=10,
        )

    def assess(self, **changes):
        return assess_snapshot(dict(self.record, **changes), now=self.now)

    def test_eligible_fixture(self):
        r = self.assess()
        self.assertTrue(r.price_eligible)
        self.assertTrue(r.demand_eligible)
        self.assertEqual(r.reasons, ())

    def test_rejects_demo_unverified_and_unauthorized(self):
        for changes in (dict(is_demo=True), dict(is_demo=None), dict(evidence_verified=False),
                        dict(source_authorized=False), dict(source_kind="mock")):
            with self.subTest(changes=changes):
                r = self.assess(**changes)
                self.assertFalse(r.price_eligible)
                self.assertFalse(r.demand_eligible)

    def test_rejects_invalid_price(self):
        for price in ("NaN", "Infinity", "-1", 0, True, 1.5, None):
            with self.subTest(price=price):
                self.assertFalse(self.assess(price=price).price_eligible)

    def test_rejects_missing_provenance(self):
        for changes in (dict(source_url=""), dict(source_url="http://example.invalid"),
                        dict(evidence_id=" "), dict(product_id="")):
            with self.subTest(changes=changes):
                self.assertFalse(self.assess(**changes).price_eligible)

    def test_rejects_non_taiwan_currency(self):
        self.assertFalse(self.assess(currency="CNY").price_eligible)
        self.assertFalse(self.assess(market="sg").price_eligible)

    def test_freshness(self):
        for observed in (self.now - timedelta(hours=25), self.now + timedelta(seconds=1),
                         self.now.replace(tzinfo=None), None):
            with self.subTest(observed=observed):
                self.assertFalse(self.assess(observed_at=observed).price_eligible)
        self.assertTrue(self.assess(observed_at=self.now - timedelta(hours=24)).price_eligible)

    def test_no_monthly_sales_inference(self):
        for period in ("lifetime", "unknown", None):
            r = self.assess(sales_period=period)
            self.assertTrue(r.price_eligible)
            self.assertFalse(r.demand_eligible)

    def test_monthly_sales_zero_is_valid_but_missing_is_not(self):
        self.assertTrue(self.assess(sales=0).demand_eligible)
        for sales in (None, -1, True, "10"):
            self.assertFalse(self.assess(sales=sales).demand_eligible)

    def test_invalid_clock(self):
        with self.assertRaises(ValueError):
            assess_snapshot(self.record, now=self.now.replace(tzinfo=None))
        with self.assertRaises(ValueError):
            assess_snapshot(self.record, now=self.now, max_age=timedelta(0))


if __name__ == "__main__":
    unittest.main()
