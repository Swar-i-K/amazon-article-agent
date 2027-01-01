import unittest
from unittest.mock import patch

from llm_generator import _make_title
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


    def test_frequently_asked_questions_heading_is_detected(self):
        result = audit_article(
            "Kitchen Trash Can Review",
            "<h1>Kitchen Trash Can Review</h1><p>Kitchen trash can options.</p>"
            "<h2>Overview</h2><h2>Features</h2><h2>Frequently Asked Questions</h2>"
            "<p>Answers to common questions.</p>",
            "kitchen trash can",
            "single",
        )
        self.assertTrue(result["checks"]["has_faq_section"])
        self.assertFalse(any("No FAQ section" in warning for warning in result["warnings"]))

    def test_missing_faq_is_reported(self):
        result = audit_article(
            "Kitchen Trash Can Review",
            "<h1>Kitchen Trash Can Review</h1><p>Kitchen trash can options.</p>"
            "<h2>Overview</h2><h2>Features</h2><h2>Verdict</h2>",
            "kitchen trash can",
            "single",
        )
        self.assertFalse(result["checks"]["has_faq_section"])
        self.assertTrue(any("No FAQ section" in warning for warning in result["warnings"]))

    @patch("llm_generator._chat", return_value="Kitchen Trash Can Review: Features, Benefits, Buying Advice and More")
    def test_generated_title_is_trimmed_at_word_boundary(self, mock_chat):
        title = _make_title("Sample product", "kitchen trash can", "single")
        self.assertLessEqual(len(title), 60)
        self.assertIn("kitchen trash can", title.lower())
        self.assertFalse(title.endswith(("r", "a", "b", "c", "d")))


if __name__ == "__main__":
    unittest.main()
