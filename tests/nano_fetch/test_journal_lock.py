"""Two processes sharing one nano-fetch journal must not both pass the replay and budget checks.

Each Journal reads the file when it is created, so before reserve() a second process (a second WebFetch hook
started at the same moment, a second crawl) checked a stale copy and paid as well.

    python3 -m unittest tests/nano_fetch/test_journal_lock.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.join(HERE, "..", "..", "skills", "nano-fetch")
sys.path[0:0] = [SKILL_DIR, os.path.join(SKILL_DIR, "xno_buyer_plan")]
from middleware import Journal  # noqa: E402

RAW_PER_XNO = 10 ** 30


def intent(key, amount=RAW_PER_XNO):
    return {"key": key, "state": "intent", "amount_raw": str(amount), "orderId": key, "url": "http://127.0.0.1/"}


class JournalReserveTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "pay.jsonl")

    def rows(self):
        with open(self.path, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]

    def test_stale_copy_cannot_replay_an_order(self):
        a, b = Journal(self.path), Journal(self.path)  # both read the empty file
        self.assertIsNone(a.reserve(intent("order-1"), budget_raw=None))
        refused = b.reserve(intent("order-1"), budget_raw=None)
        self.assertEqual(refused[0], "replayed")
        self.assertEqual(len(self.rows()), 1)

    def test_stale_copy_cannot_overspend_the_budget(self):
        a, b = Journal(self.path), Journal(self.path)
        budget = 3 * RAW_PER_XNO // 2  # room for one 1 XNO order, not two
        self.assertIsNone(a.reserve(intent("order-1"), budget))
        refused = b.reserve(intent("order-2"), budget)
        self.assertEqual(refused[0], "over_budget")
        self.assertEqual([r["key"] for r in self.rows()], ["order-1"])

    def test_within_budget_both_are_written(self):
        a, b = Journal(self.path), Journal(self.path)
        self.assertIsNone(a.reserve(intent("order-1"), 2 * RAW_PER_XNO))
        self.assertIsNone(b.reserve(intent("order-2"), 2 * RAW_PER_XNO))
        self.assertEqual(sorted(r["key"] for r in self.rows()), ["order-1", "order-2"])
        self.assertIn("order-1", b)  # b read the file again under the lock

    def test_parallel_processes_spend_no_more_than_the_budget(self):
        go = os.path.join(self.dir, "go")
        child = (
            "import os, sys, time\n"
            "sys.path[0:0] = [%r, %r]\n"
            "from middleware import Journal\n"
            "j = Journal(%r)\n"
            "while not os.path.exists(%r): time.sleep(0.005)\n"
            "r = j.reserve({'key': sys.argv[1], 'state': 'intent', 'amount_raw': str(10 ** 30)}, 2 * 10 ** 30)\n"
            "print('ok' if r is None else r[0])\n"
        ) % (SKILL_DIR, os.path.join(SKILL_DIR, "xno_buyer_plan"), self.path, go)
        procs = [subprocess.Popen([sys.executable, "-I", "-c", child, "order-%d" % i], stdout=subprocess.PIPE,
                                  text=True) for i in range(6)]
        time.sleep(1.0)  # every child has read the empty journal and is waiting
        open(go, "w").close()
        answers = sorted(p.communicate(timeout=60)[0].strip() for p in procs)
        self.assertEqual(answers, ["ok", "ok", "over_budget", "over_budget", "over_budget", "over_budget"])
        self.assertEqual(len(self.rows()), 2)


if __name__ == "__main__":
    unittest.main()
