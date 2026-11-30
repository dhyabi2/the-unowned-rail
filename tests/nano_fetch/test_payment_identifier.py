"""FRONTIER 119 (e): settle_402's x402 v2 envelope echoes the offer's `resource` and its `payment-identifier`
extension with info.id set. Only fields are added; a malformed id refuses before anything is journalled or
signed. Loopback-free: settle_402 is called on a PAYMENT-REQUIRED header; the block signer is the stub of
test_exact_block (dummy signature, no key, nothing published).

    python3 -m unittest tests/nano_fetch/test_payment_identifier.py
"""
import base64
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_fetch as tf  # noqa: E402,F401  (puts skills/nano-fetch and its xno_buyer_plan on sys.path)
from test_exact_block import BlockSigner  # noqa: E402
from client_fit import account_from_key  # noqa: E402
from middleware import Journal, settle_402, v2_extras  # noqa: E402

PAY_TO = account_from_key(bytes([21]) * 32)
AMOUNT = str(10 ** 30 // 20)          # 0.05 XNO, derived from 1 XNO = 10**30 raw
CAP = str(10 ** 30 // 10)
URL = "https://seller.example/v1/agent/payments/x"
RESOURCE = {"url": URL}


def offer(ident=None, extra_ext=None, version=2):
    doc = {"x402Version": version, "resource": RESOURCE,
           "accepts": [{"scheme": "exact", "network": "nano:mainnet", "asset": "XNO", "payTo": PAY_TO,
                        "amount": AMOUNT, "maxTimeoutSeconds": 300}]}
    ext = {}
    if ident is not None:
        ext["payment-identifier"] = ident
    if extra_ext:
        ext.update(extra_ext)
    if ext:
        doc["extensions"] = ext
    return doc


def hdr(doc):
    return {"PAYMENT-REQUIRED": base64.b64encode(json.dumps(doc).encode("utf-8")).decode("ascii")}


def envelope(r):
    return json.loads(base64.b64decode(r["header"][1]))


class PaymentIdentifier(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.jpath = os.path.join(self.dir, "journal.jsonl")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def settle(self, doc, payment_id=None, bs=None):
        self.bs = bs or BlockSigner()
        return settle_402(hdr(doc), b"", URL, None, Journal(self.jpath), CAP, int(CAP) * 10,
                          block_signer=self.bs, payment_id=payment_id)

    def rows(self):
        if not os.path.exists(self.jpath):
            return []
        with open(self.jpath, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]

    def test_offer_own_id_wins_over_the_callers_key(self):
        own = "req_" + "a" * 28
        r = self.settle(offer({"info": {"required": True, "id": own}}), payment_id="caller-key-0123456789")
        self.assertTrue(r["ok"], r)
        self.assertEqual(envelope(r)["extensions"]["payment-identifier"]["info"]["id"], own)

    def test_callers_key_used_when_offer_names_none(self):
        r = self.settle(offer({"info": {"required": True}}), payment_id="5b0f3a2e-8d4c-4f6a-9b1e-2c7d8e9f0a1b")
        env = envelope(r)
        self.assertEqual(env["extensions"]["payment-identifier"]["info"],
                         {"required": True, "id": "5b0f3a2e-8d4c-4f6a-9b1e-2c7d8e9f0a1b"})
        self.assertEqual(env["resource"], RESOURCE)

    def test_derived_id_is_stable_for_one_quote_and_differs_for_another(self):
        doc = offer({"info": {"required": True}})
        plan = {"x402Version": 2, "journal_key": "seller|%s|%s|" % (PAY_TO, AMOUNT)}
        a, _ = v2_extras(doc, plan)
        b, _ = v2_extras(doc, dict(plan))
        c, _ = v2_extras(doc, dict(plan, journal_key=plan["journal_key"] + "other"))
        ida = a["extensions"]["payment-identifier"]["info"]["id"]
        self.assertRegex(ida, r"^pay_[0-9a-f]{32}$")
        self.assertEqual(ida, b["extensions"]["payment-identifier"]["info"]["id"])
        self.assertNotEqual(ida, c["extensions"]["payment-identifier"]["info"]["id"])
        r = self.settle(doc)
        self.assertRegex(envelope(r)["extensions"]["payment-identifier"]["info"]["id"], r"^pay_[0-9a-f]{32}$")

    def test_malformed_offer_id_refuses_before_journal_and_signer(self):
        r = self.settle(offer({"info": {"required": True, "id": "short"}}))
        self.assertEqual(r["error"], "bad_payment_id")
        self.assertEqual((self.bs.calls, self.rows()), ([], []))

    def test_malformed_caller_key_refuses_before_journal_and_signer(self):
        r = self.settle(offer({"info": {"required": True}}), payment_id="has spaces and !!! in it")
        self.assertEqual(r["error"], "bad_payment_id")
        self.assertEqual((self.bs.calls, self.rows()), ([], []))

    def test_caller_key_ignored_when_offer_asks_for_no_identifier(self):
        r = self.settle(offer(), payment_id="has spaces and !!! in it")
        env = envelope(r)
        self.assertNotIn("extensions", env)
        self.assertEqual(env["resource"], RESOURCE)

    def test_other_extensions_are_not_echoed(self):
        r = self.settle(offer({"info": {"required": False}}, extra_ext={"bazaar": {"info": {"x": 1}}}))
        self.assertEqual(set(envelope(r)["extensions"]), {"payment-identifier"})

    def test_amount_payto_and_block_unchanged(self):
        r = self.settle(offer({"info": {"required": True}}))
        env = envelope(r)
        self.assertEqual(env["accepted"], offer()["accepts"][0])
        self.assertEqual(self.bs.calls, [{"network": "nano:mainnet", "payTo": PAY_TO, "amount_raw": AMOUNT,
                                          "work_threshold": None}])
        self.assertEqual(set(env["payload"]), {"block"})

    def test_v1_envelope_gets_nothing_added(self):
        self.assertEqual(v2_extras(offer({"info": {"required": True}}, version=1), {"x402Version": 1,
                                                                                     "journal_key": "k"}),
                         ({}, None))


if __name__ == "__main__":
    unittest.main()
