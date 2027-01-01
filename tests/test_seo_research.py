import unittest

from seo_research import audit_article, classify_intent, format_research_brief, research_keyword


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

    def test_article_audit_checks_title_intro_and_headings(self):
        result = audit_article(
            "Best Kitchen Trash Can Review",
            "<h1>Best Kitchen Trash Can Review</h1><p>Best kitchen trash can options explained.</p>"
            "<h2>Overview</h2><h2>Features</h2><h2>FAQs</h2>",
            "kitchen trash can",
            "single",
        )
        self.assertTrue(result["checks"]["title_contains_focus_keyword"])
        self.assertTrue(result["checks"]["opening_paragraph_contains_focus_keyword"])
        self.assertTrue(result["checks"]["exactly_one_h1"])
        self.assertTrue(result["checks"]["has_faq_section"])
        self.assertTrue(result["suggested_slug"])

    def test_empty_seed_is_rejected(self):
        with self.assertRaises(ValueError):
            research_keyword("   ")

    def test_non_us_market_is_rejected(self):
        with self.assertRaises(ValueError):
            research_keyword("kitchen trash can", market="UK")


if __name__ == "__main__":
    unittest.main()
