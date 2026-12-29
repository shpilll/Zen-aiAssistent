import json
import unittest

import llm_benchmark as benchmark


OK = dict(good=True, ms=4000, status="answer", error=None, stats=[{}])


class BenchmarkTests(unittest.TestCase):
    def test_failed_turn_not_a_speedup(self):
        failed = dict(OK, good=False, ms=100, status="error", error="429")
        result = benchmark.summarize([OK, failed])
        self.assertEqual(result["success_rate"], 0.5)
        self.assertEqual(result["median_ms"], 4000)
        self.assertEqual(result["p95_ms"], 4000)
        self.assertEqual(result["errors"], {"429": 1})
        self.assertEqual(result["posts"], 2)
        self.assertTrue(result["small_sample"])

    def test_nearest_rank_for_twenty_successes(self):
        result = benchmark.summarize([dict(OK, ms=i) for i in range(20, 0, -1)])
        self.assertEqual(result["p95_ms"], 19)
        self.assertFalse(result["small_sample"])

    def test_no_correct_answers(self):
        result = benchmark.summarize([dict(OK, good=False), dict(OK, good=False, error="timeout")])
        self.assertIsNone(result["median_ms"])
        self.assertIsNone(result["p95_ms"])
        self.assertEqual(result["errors"], {"incorrect": 1, "timeout": 1})
        self.assertIsNone(result["prompt_tokens"])

    def test_partial_usage_and_ttft(self):
        stats = [{}, dict(prompt_tokens=21, completion_tokens=0, ttft_ms=80)]
        result = benchmark.summarize([dict(OK, stats=stats)])
        self.assertEqual(result["prompt_tokens"], 21)
        self.assertEqual(result["completion_tokens"], 0)
        self.assertEqual(result["median_ttft_ms"], 80)
        self.assertEqual(result["coverage"], {"prompt_tokens": 1, "completion_tokens": 1, "ttft_ms": 1})

    def test_first_and_repeat_per_model_and_case(self):
        lines = [json.dumps(dict(OK, model=m, i=i, ms=t, answer="private"))
                 for m, i, t in [("a", 0, 3), ("b", 0, 4), ("a", 1, 5), ("a", 0, 6), ("a", 0, 8)]]
        report = benchmark.report(lines)
        self.assertNotIn("private", json.dumps(report))
        self.assertEqual([r["median_ms"] for r in report], [3, 4, 5, 7])
        self.assertEqual(report[-1]["sample"], "repeat")
