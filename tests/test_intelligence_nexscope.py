"""Synthetic contract fixtures; never call a live endpoint."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import unittest
from unittest.mock import patch

from intelligence.nexscope import build_query, fetch_search, qualify_response, ENDPOINT


class NexscopeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026,12,4,tzinfo=timezone.utc)
        self.row = dict(shopId="123",pid="456",title="fixture",
                        productUrl="https://shopee.tw/product/123/456?tracking=1",
                        currency="TWD",price=Decimal("100.25"),minPrice=Decimal("100.25"),
                        maxPrice=Decimal("100.25"),skuNumber=1,status=1,notExist=0,
                        lastModiTime=self.now.isoformat(),statTime=self.now.isoformat(),
                        sold=20,estimateSold=200,historicalSold=2000)

    def qualify(self,*rows,**changes):
        data=dict(sourceType="shopee",products=list(rows),totalSize=100,costToken=10)
        return qualify_response(dict(code=0,data=data,**changes),now=self.now)

    def test_documented_mapping(self):
        r=self.qualify(self.row)
        self.assertEqual(r["qualified"],1)
        item=r["candidates"][0]
        self.assertEqual(item["candidate"]["product_id"],"123-456")
        self.assertEqual(item["candidate"]["price"],"100.25")
        self.assertEqual(item["candidate"]["sales"],20)
        self.assertEqual(item["provider_estimated_30d"],200)
        self.assertEqual(item["candidate"]["source_url"],"https://shopee.tw/product/123/456")
        self.assertFalse(r["database_written"])

    def test_no_inferred_monthly_sales(self):
        for changes in (dict(sold=None),dict(statTime=None),dict(statTime="2026-12-04 00:00:00"),
                        dict(statTime=(self.now-timedelta(hours=1)).isoformat())):
            item=self.qualify(dict(self.row,**changes))["candidates"][0]
            self.assertIsNone(item["candidate"]["sales"])
            self.assertEqual(item["candidate"]["sales_period"],"unknown")

    def test_no_assumed_price_freshness(self):
        for stamp in (None,"2026-12-04","2026-12-04 00:00:00",
                      (self.now-timedelta(hours=25)).isoformat(),(self.now+timedelta(seconds=1)).isoformat()):
            self.assertEqual(self.qualify(dict(self.row,lastModiTime=stamp))["qualified"],0)

    def test_price_identity_currency_and_listing_guards(self):
        for changes in (dict(currency=None),dict(currency="VND"),dict(skuNumber=2),
                        dict(minPrice=1),dict(price="NaN"),dict(pid="other"),dict(status=0),
                        dict(notExist=1),dict(productUrl="https://shopee.tw.evil.test/product/123/456"),
                        dict(productUrl="https://shopee.tw/product/123/999")):
            with self.subTest(changes=changes):
                self.assertEqual(self.qualify(dict(self.row,**changes))["qualified"],0)

    def test_duplicate_excludes_every_occurrence(self):
        self.assertEqual(self.qualify(self.row,self.row)["qualified"],0)
        self.assertEqual(self.qualify(dict(self.row,status=0),self.row)["qualified"],0)

    def test_envelope_and_size(self):
        for body in ({"code":11209},{"code":False,"data":{}},{"data":{}},
                     {"code":0,"data":{"sourceType":"other","products":[]}},
                     {"code":0,"data":{"sourceType":"shopee","products":[self.row]*21}}):
            with self.assertRaises(ValueError):
                qualify_response(body,now=self.now)
        self.assertEqual(self.qualify()["received"],0)

    def test_bounded_request(self):
        self.assertEqual(build_query(" test ","TW",20)["keyword"],"test")
        for args in (("","TW",20),("a","SG",20),("a","TW",21),("a","TW",True)):
            with self.assertRaises(ValueError):
                build_query(*args)

    @patch("intelligence.nexscope.urllib.request.build_opener")
    def test_no_call_without_approval(self,mock):
        for flags in (dict(attested=False,allow_charge=True),dict(attested=True,allow_charge=False)):
            with self.assertRaises(ValueError):
                fetch_search(build_query("a","TW"),key="fixture",**flags)
        mock.assert_not_called()

    @patch("intelligence.nexscope.urllib.request.build_opener")
    def test_one_call_decimal_decode(self,mock):
        response=mock.return_value.open.return_value.__enter__.return_value
        response.status=200
        response.headers.get_content_type.return_value="application/json"
        response.read.return_value=b'{"code":0,"data":{"price":100.25}}'
        result=fetch_search(build_query("a","TW"),key="fixture",attested=True,allow_charge=True)
        self.assertEqual(result["data"]["price"],Decimal("100.25"))
        mock.return_value.open.assert_called_once()
        req=mock.return_value.open.call_args.args[0]
        self.assertEqual(req.full_url,ENDPOINT)
        self.assertEqual(req.get_header("Authorization"),"Bearer fixture")
        self.assertEqual(json.loads(req.data)["pageSize"],20)
