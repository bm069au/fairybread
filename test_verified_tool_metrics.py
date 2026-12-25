import unittest

from verified_tool_metrics import measure_prompt_savings

class VerifiedToolMetricsTests(unittest.TestCase):

    def measure(self, before, after):
        return measure_prompt_savings(
            before,
            after,
            encode=str.split,
            tokenizer_name="unit-test-whitespace-tokenizer",
        )

    def test_accounting(self):
        result = self.measure("one two three four", "one two")
        self.assertEqual(result["before_tokens"], 4)
        self.assertEqual(result["after_tokens"], 2)
        self.assertEqual(result["saved_tokens"], 2)
        self.assertEqual(result["saved_percent"], 50.0)

    def test_regression_is_not_hidden(self):
        result = self.measure("one", "one two")
        self.assertEqual(result["saved_tokens"], -1)
        self.assertEqual(result["saved_percent"], -100.0)

    def test_empty_baseline(self):
        result = self.measure("", "")
        self.assertEqual(result["saved_tokens"], 0)
        self.assertIsNone(result["saved_percent"])

    def test_reproducible_prompt_digests(self):
        first = self.measure("before", "after")
        second = self.measure("before", "after")
        self.assertEqual(first, second)
        self.assertNotEqual(
            first["before_sha256"], first["after_sha256"]
        )

    def test_missing_tokenizer_rejected(self):
        with self.assertRaises(TypeError):
            measure_prompt_savings(
                "before",
                "after",
                encode=None,
                tokenizer_name="missing",
            )

if __name__ == "__main__":
    unittest.main()