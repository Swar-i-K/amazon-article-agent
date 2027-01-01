"""
Independent Amazon product-page reader.

Amazon may block automated access. This module reports the observed failure
instead of claiming to bypass CAPTCHAs or fabricating product information.
"""
import json
import random
import re
import time
from dataclasses import dataclass, field
from typing import Optional, List
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

AMAZON_DOMAIN = "https://www.amazon.com"
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
]


@dataclass
class Product:
    asin: str
    title: Optional[str] = None
    price: Optional[str] = None
    rating: Optional[str] = None
    review_count: Optional[str] = None
    image_url: Optional[str] = None
    features: List[str] = field(default_factory=list)
    url: str = ""
    ok: bool = False
    error: Optional[str] = None
    source: Optional[str] = None
    diagnostics: dict = field(default_factory=dict)


def _clean(value):
    if value is None:
        return None
    value = re.sub(r"\s+", " ", str(value)).strip()
    return value or None


def _jsonld_objects(soup):
    for script in soup.select('script[type="application/ld+json"]'):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            item = stack.pop(0)
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                graph = item.get("@graph")
                if isinstance(graph, list):
                    stack.extend(graph)
                yield item


def _first_product_jsonld(soup):
    for item in _jsonld_objects(soup):
        types = item.get("@type", [])
        if isinstance(types, str):
            types = [types]
        if any(str(t).lower().rstrip("/").split("/")[-1] == "product" for t in types):
            return item
    return {}


def _looks_like_captcha(html):
    lowered = (html or "").lower()
    markers = [
        "enter the characters you see below",
        "api-services-support@amazon.com",
        "sorry, we just need to make sure you're not a robot",
        "validatecaptcha",
    ]
    return any(marker in lowered for marker in markers)


def _parse_html(asin, url, html):
    soup = BeautifulSoup(html or "", "html.parser")
    structured = _first_product_jsonld(soup)

    title_el = soup.select_one("#productTitle")
    title = _clean(title_el.get_text(" ", strip=True)) if title_el else None
    if not title:
        for selector in ['meta[property="og:title"]', 'meta[name="title"]']:
            el = soup.select_one(selector)
            if el and el.get("content"):
                title = _clean(el["content"])
                if title:
                    break
    if not title and structured.get("name"):
        title = _clean(structured.get("name"))
    if not title and soup.title:
        title = _clean(soup.title.get_text(" ", strip=True))
        if title and title.lower().endswith(" : amazon.com"):
            title = title[:-len(" : amazon.com")].strip()
    if title and title.lower() in {"amazon.com", "amazon"}:
        title = None
    if title and title.lower().startswith("amazon.com :"):
        title = title.split(":", 1)[1].strip() or None

    price = None
    for selector in [
        "span.a-price span.a-offscreen", "#priceblock_ourprice",
        "#priceblock_dealprice", "#corePrice_feature_div span.a-offscreen",
    ]:
        el = soup.select_one(selector)
        if el and _clean(el.get_text(" ", strip=True)):
            price = _clean(el.get_text(" ", strip=True))
            break
    offers = structured.get("offers")
    if not price and isinstance(offers, dict) and offers.get("price") is not None:
        currency = offers.get("priceCurrency")
        price = f"{currency} {offers['price']}" if currency else str(offers["price"])
    elif not price and isinstance(offers, list):
        first_offer = next((x for x in offers if isinstance(x, dict) and x.get("price") is not None), None)
        if first_offer:
            currency = first_offer.get("priceCurrency")
            price = f"{currency} {first_offer['price']}" if currency else str(first_offer["price"])

    rating = None
    rating_el = soup.select_one("span.a-icon-alt")
    if rating_el:
        match = re.search(r"[\d.]+\s*out of 5", rating_el.get_text(" ", strip=True))
        if match:
            rating = match.group(0)
    aggregate = structured.get("aggregateRating") or {}
    if not rating and isinstance(aggregate, dict) and aggregate.get("ratingValue") is not None:
        rating = str(aggregate["ratingValue"])

    review_count = None
    count_el = soup.select_one("#acrCustomerReviewText")
    if count_el:
        match = re.search(r"[\d,]+", count_el.get_text(" ", strip=True))
        if match:
            review_count = match.group(0)
    if not review_count and isinstance(aggregate, dict):
        count = aggregate.get("reviewCount") or aggregate.get("ratingCount")
        if count is not None:
            review_count = str(count)

    image_url = None
    image_el = soup.select_one("#landingImage") or soup.select_one("#imgBlkFront")
    if image_el:
        image_url = image_el.get("data-old-hires") or image_el.get("src")
        if not image_url and image_el.get("data-a-dynamic-image"):
            try:
                images = json.loads(image_el["data-a-dynamic-image"])
                image_url = next(iter(images), None)
            except (json.JSONDecodeError, TypeError):
                pass
    if not image_url:
        image = structured.get("image")
        image_url = image[0] if isinstance(image, list) and image else image if isinstance(image, str) else None

    features = []
    for li in soup.select("#feature-bullets ul li span.a-list-item"):
        value = _clean(li.get_text(" ", strip=True))
        if value and "asin" not in value.lower() and value not in features:
            features.append(value)
    if not features and structured.get("description"):
        description = _clean(structured["description"])
        if description:
            features.append(description)
    return Product(
        asin=asin, url=url, title=title, price=price, rating=rating,
        review_count=review_count, image_url=image_url, features=features[:8],
    )



def _firecrawl_scrape_asin(asin, url):
    """Fallback to Firecrawl v2; keyless mode is supported with usage limits."""
    if os.environ.get("FIRECRAWL_ENABLED", "true").strip().lower() in {"0", "false", "no"}:
        return Product(asin=asin, url=url, error="firecrawl_disabled",
                       source="firecrawl", diagnostics={"provider": "firecrawl", "status": "disabled"})
    headers = {"Content-Type": "application/json"}
    api_key = os.environ.get("FIRECRAWL_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "url": url, "formats": ["html", "rawHtml"], "onlyMainContent": False,
        "waitFor": 1200, "timeout": 30000, "maxAge": 0,
    }
    try:
        response = requests.post("https://api.firecrawl.dev/v2/scrape",
                                 headers=headers, json=payload, timeout=45)
        status = response.status_code
        if status >= 400:
            return Product(asin=asin, url=url, error=f"firecrawl_http_{status}",
                           source="firecrawl",
                           diagnostics={"provider": "firecrawl", "http_status": status,
                                        "response_excerpt": _clean(response.text)[:300]})
        result = response.json()
        if not result.get("success"):
            return Product(asin=asin, url=url, error="firecrawl_unsuccessful_response",
                           source="firecrawl",
                           diagnostics={"provider": "firecrawl", "response": str(result)[:300]})
        data = result.get("data") or {}
        metadata = data.get("metadata") or {}
        html = data.get("rawHtml") or data.get("html") or ""
        if not html:
            return Product(asin=asin, url=url, error="firecrawl_returned_no_html",
                           source="firecrawl", diagnostics={"provider": "firecrawl", "metadata": metadata})
        product = _parse_html(asin, url, html)
        if not product.title:
            candidate = _clean(metadata.get("title"))
            if candidate and candidate.lower() not in {"amazon.com", "amazon"}:
                product.title = candidate
        final_url = _clean(metadata.get("url") or metadata.get("sourceURL") or "")
        asin_in_page = asin.lower() in html.lower()
        final_url_matches = f"/dp/{asin.lower()}" in final_url.lower() if final_url else False
        diag = {
            "provider": "firecrawl", "http_status": status,
            "final_url": final_url or None, "page_title": metadata.get("title"),
            "status_code": metadata.get("statusCode"),
            "credits_used": (result.get("metadata") or {}).get("creditsUsed"),
        }
        if not (asin_in_page or final_url_matches):
            product.title = None
            product.error = "firecrawl_page_did_not_confirm_requested_asin"
        elif not product.title:
            product.error = "firecrawl_title_not_found"
        else:
            product.ok = True
            product.source = "firecrawl"
            product.diagnostics = diag
            return product
        product.source = "firecrawl"
        product.diagnostics = diag
        return product
    except requests.RequestException as exc:
        return Product(asin=asin, url=url, error=f"firecrawl_request_error:{type(exc).__name__}",
                       source="firecrawl", diagnostics={"provider": "firecrawl", "error": str(exc)[:240]})
    except (ValueError, TypeError, KeyError) as exc:
        return Product(asin=asin, url=url, error=f"firecrawl_parse_error:{type(exc).__name__}",
                       source="firecrawl", diagnostics={"provider": "firecrawl", "error": str(exc)[:240]})


def scrape_asin(asin, retries=2, headless=True):
    """Read a product page, classify common failures, and retry transient errors."""
    asin = str(asin).strip().upper()
    url = f"{AMAZON_DOMAIN}/dp/{asin}"
    if not re.fullmatch(r"[A-Z0-9]{10}", asin):
        return Product(asin=asin, url=url, error="invalid_asin_format")
    last_error = "unknown_scrape_error"
    attempts = []

    for attempt in range(1, max(1, retries) + 1):
        browser = None
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=headless)
                context = browser.new_context(
                    user_agent=random.choice(USER_AGENTS),
                    locale="en-US",
                    viewport={"width": 1366, "height": 900},
                )
                page = context.new_page()
                response = page.goto(url, timeout=30000, wait_until="domcontentloaded")
                status = response.status if response else None
                try:
                    page.wait_for_selector("#productTitle, script[type='application/ld+json']", timeout=7000)
                except PWTimeout:
                    pass
                page.wait_for_timeout(1000)
                html = page.content()
                final_url = page.url
            page_title = page.title()
            body_excerpt = _clean(page.locator("body").inner_text(timeout=3000))[:320]
                context.close()
                browser.close()
                browser = None

            if _looks_like_captcha(html) or "validatecaptcha" in final_url.lower():
                last_error = "captcha_or_block"
                attempts.append({"provider": "amazon_playwright", "attempt": attempt, "http_status": status, "final_url": final_url, "page_title": page_title, "body_excerpt": body_excerpt, "classification": last_error})
            elif status in (404, 410):
                last_error = f"http_{status}_not_found"
                attempts.append({"provider": "amazon_playwright", "attempt": attempt, "http_status": status, "final_url": final_url, "page_title": page_title, "classification": last_error})
            elif status in (429, 503):
                last_error = f"http_{status}_rate_limited_or_blocked"
                attempts.append({"provider": "amazon_playwright", "attempt": attempt, "http_status": status, "final_url": final_url, "page_title": page_title, "classification": last_error})
            elif status and status >= 400:
                last_error = f"http_{status}"
                attempts.append({"provider": "amazon_playwright", "attempt": attempt, "http_status": status, "final_url": final_url, "page_title": page_title, "classification": last_error})
            else:
                product = _parse_html(asin, url, html)
                if product.title:
                    product.ok = True
                    product.source = "amazon_playwright"
                    product.diagnostics = {"provider": "amazon_playwright", "http_status": status, "final_url": final_url, "page_title": page_title, "attempts": attempts}
                    return product
                lowered = (html or "").lower()
                if any(term in lowered for term in ["currently unavailable", "product not found", "page not found"]):
                    last_error = "product_unavailable_or_not_found"
                else:
                    last_error = "title_not_found_after_selector_and_jsonld_fallbacks"
                attempts.append({"provider": "amazon_playwright", "attempt": attempt, "http_status": status, "final_url": final_url, "page_title": page_title, "body_excerpt": body_excerpt, "classification": last_error})

        except Exception as exc:
            last_error = f"browser_error:{type(exc).__name__}:{str(exc)[:180]}"
            attempts.append({"provider": "amazon_playwright", "attempt": attempt, "classification": last_error})
        finally:
            if browser is not None:
                try:
                    browser.close()
                except Exception:
                    pass

        if attempt < max(1, retries):
            time.sleep(min(2 * attempt, 5))

    print(f"    AMAZON SCRAPER DIAGNOSTICS {asin}: {json.dumps(attempts, ensure_ascii=False)[:1200]}")
    fallback = _firecrawl_scrape_asin(asin, url)
    fallback.diagnostics = {**(fallback.diagnostics or {}), "amazon_attempts": attempts, "amazon_last_error": last_error}
    if fallback.ok:
        print(f"    FIRECRAWL FALLBACK SUCCEEDED for {asin}: {fallback.title[:90]}")
        return fallback
    fallback.error = f"amazon:{last_error};{fallback.error or 'firecrawl_failed'}"
    print(f"    FIRECRAWL FALLBACK FAILED for {asin}: {fallback.error}; diagnostics={json.dumps(fallback.diagnostics, ensure_ascii=False)[:1000]}")
    return fallback


def scrape_many(asins, delay_range=(3, 6)):
    results = []
    for index, asin in enumerate(asins):
        results.append(scrape_asin(asin))
        if index < len(asins) - 1:
            time.sleep(random.uniform(*delay_range))
    return results


if __name__ == "__main__":
    import sys
    test_asin = sys.argv[1] if len(sys.argv) > 1 else "B0CHWRXH8B"
    print(json.dumps(scrape_asin(test_asin).__dict__, indent=2, ensure_ascii=False))
