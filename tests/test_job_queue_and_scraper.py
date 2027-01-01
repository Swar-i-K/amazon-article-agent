import csv
import json
import os
import tempfile
import unittest
from unittest.mock import patch, Mock

from main import load_jobs, load_manual_products, get_product
from scraper import Product, _parse_html, _is_checkpoint_page, _firecrawl_scrape_asin


class JobQueueTests(unittest.TestCase):
    def test_jobs_csv_is_the_queue_and_validates_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "jobs.csv")
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["type", "focus_keyword", "asins"])
                writer.writerow(["single", "desk trash can", "B07B8GX69W"])
                writer.writerow(["vs", "trash can comparison", "bad;B07PBV75T2"])
            jobs = load_jobs(path)
            self.assertEqual(len(jobs), 2)
            self.assertEqual(jobs[0]["asins"], ["B07B8GX69W"])
            self.assertEqual(jobs[0]["validation_errors"], [])
            self.assertTrue(any("invalid_asin_format" in e for e in jobs[1]["validation_errors"]))

    def test_empty_manual_data_is_optional(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "manual_data.csv")
            open(path, "w", encoding="utf-8").close()
            self.assertEqual(load_manual_products(path), {})

    def test_missing_manual_data_is_optional(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "missing.csv")
            self.assertEqual(load_manual_products(path), {})

    def test_bad_manual_header_does_not_block_jobs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "manual_data.csv")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("wrong,columns\\nvalue,here\\n")
            self.assertEqual(load_manual_products(path), {})


class AmazonParserTests(unittest.TestCase):
    def test_jsonld_product_fallback_extracts_core_facts(self):
        html = """
        <html><head>
        <script type="application/ld+json">
        {
          "@context": "https://schema.org/",
          "@type": "Product",
          "name": "Example Stainless Steel Trash Can",
          "image": ["https://example.com/product.jpg"],
          "description": "A stainless steel kitchen trash can.",
          "offers": {"@type": "Offer", "price": "49.99", "priceCurrency": "USD"},
          "aggregateRating": {"@type": "AggregateRating", "ratingValue": "4.6", "reviewCount": "1200"}
        }
        </script>
        </head><body></body></html>
        """
        product = _parse_html("B07B8GX69W", "https://www.amazon.com/dp/B07B8GX69W", html)
        self.assertEqual(product.title, "Example Stainless Steel Trash Can")
        self.assertEqual(product.price, "USD 49.99")
        self.assertEqual(product.rating, "4.6")
        self.assertEqual(product.review_count, "1200")
        self.assertEqual(product.image_url, "https://example.com/product.jpg")
        self.assertTrue(product.features)

    def test_amazon_product_title_selector_is_supported(self):
        html = '<html><body><span id="productTitle">  Example Product  </span></body></html>'
        product = _parse_html("B07B8GX69W", "https://www.amazon.com/dp/B07B8GX69W", html)
        self.assertEqual(product.title, "Example Product")



    @patch("main.scrape_asin")
    def test_product_results_are_cached_across_jobs(self, scrape):
        product = Product(
            asin="B07B8GX69W", title="Cached Product",
            url="https://www.amazon.com/dp/B07B8GX69W",
            ok=True, source="amazon_playwright",
        )
        scrape.return_value = product
        cache = {}
        first, first_source = get_product("B07B8GX69W", {}, cache)
        second, second_source = get_product("B07B8GX69W", {}, cache)
        self.assertIs(first, second)
        self.assertEqual(first_source, "amazon_playwright")
        self.assertEqual(second_source, "amazon_playwright")
        scrape.assert_called_once()


class AmazonCheckpointDetectionTests(unittest.TestCase):
    def test_checkpoint_continue_url_is_detected_even_with_http_200_page_html(self):
        self.assertTrue(_is_checkpoint_page(
            "https://www.amazon.com/checkpoint/continue?token=example",
            "<html><head><title>Amazon</title></head><body>Continue</body></html>",
        ))

    def test_validate_captcha_url_is_detected(self):
        self.assertTrue(_is_checkpoint_page(
            "https://www.amazon.com/errors/validateCaptcha",
            "<html><body>Generic page</body></html>",
        ))

    def test_normal_product_url_is_not_a_checkpoint(self):
        self.assertFalse(_is_checkpoint_page(
            "https://www.amazon.com/dp/B07B8GX69W",
            "<html><body><span id='productTitle'>Example</span></body></html>",
        ))



class FirecrawlFallbackTests(unittest.TestCase):
    @patch("scraper.requests.post")
    def test_firecrawl_fallback_parses_confirmed_product_page(self, post):
        asin = "B07B8GX69W"
        html = f"""
        <html><head>
        <script type="application/ld+json">
        {{
          "@context": "https://schema.org/",
          "@type": "Product",
          "name": "Verified Firecrawl Product",
          "image": ["https://example.com/item.jpg"],
          "description": "A verified product description.",
          "offers": {{"@type": "Offer", "price": "39.99", "priceCurrency": "USD"}}
        }}
        </script>
        </head><body><div>ASIN {asin}</div></body></html>
        """
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "success": True,
            "data": {
                "rawHtml": html,
                "metadata": {
                    "url": f"https://www.amazon.com/dp/{asin}",
                    "title": "Verified Firecrawl Product",
                    "statusCode": 200,
                },
            },
            "metadata": {"creditsUsed": 1},
        }
        post.return_value = response
        with patch.dict("os.environ", {"FIRECRAWL_API_KEY": "test-key", "FIRECRAWL_ENABLED": "true"}, clear=False):
            product = _firecrawl_scrape_asin(asin, f"https://www.amazon.com/dp/{asin}")
        self.assertTrue(product.ok)
        self.assertEqual(product.source, "firecrawl")
        self.assertEqual(product.title, "Verified Firecrawl Product")
        self.assertEqual(product.price, "USD 39.99")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer test-key")

    @patch("scraper.requests.post")
    def test_firecrawl_rejects_page_that_does_not_confirm_requested_asin(self, post):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "success": True,
            "data": {
                "html": "<html><head><title>Generic Amazon</title></head><body>Welcome</body></html>",
                "metadata": {"url": "https://www.amazon.com/", "title": "Amazon"},
            },
        }
        post.return_value = response
        product = _firecrawl_scrape_asin("B07B8GX69W", "https://www.amazon.com/dp/B07B8GX69W")
        self.assertFalse(product.ok)
        self.assertEqual(product.error, "firecrawl_page_did_not_confirm_requested_asin")

if __name__ == "__main__":
    unittest.main()
