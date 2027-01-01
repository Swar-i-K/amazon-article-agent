import unittest

from seo_research import classify_intent, format_research_brief, research_keyword


class KeywordResearchTests(unittest.TestCase):
    def test_comparison_intent(self):
        self.assertEqual(classify_intent("trash can vs recycling bin"), "commercial_investigation")

    def test_best_product_intent(self):
        self.assertEqual(classify_intent("best kitchen trash cans"), "commercial_investigation")

    def test_question_intent(self):
        self.assertEqual(classify_intent("how to choose a kitchen trash can"), "informational")

    def test_unknown_metrics_are_not_fabricated(self):
        brief = format_research_brief({
            "seed_keyword": "kitchen trash can",
            "seed_intent": "mixed_or_unclear",
            "research_status": "signals_found",
            "observed_suggestions": [],
            "question_queries": [],
        })
        self.assertIn("do not invent search volume", brief)
        self.assertIn("Metrics unavailable", brief)

    def test_empty_seed_is_rejected(self):
        with self.assertRaises(ValueError):
            research_keyword("   ")

    def test_non_us_market_is_rejected(self):
        with self.assertRaises(ValueError):
            research_keyword("kitchen trash can", market="UK")


if __name__ == "__main__":
    unittest.main()
