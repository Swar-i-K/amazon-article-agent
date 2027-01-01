"""
main.py
Reads jobs.csv as the sole job queue. manual_data.csv is optional product
fact fallback; an absent, empty, or unusable manual file never blocks jobs.
"""
import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

from scraper import Product, scrape_asin
from llm_generator import generate_list_article, generate_single_article, generate_vs_article, get_provider_events
from doc_writer import html_to_docx, safe_filename
from seo_research import audit_article, research_keyword

JOBS_FILE = "jobs.csv"
MANUAL_DATA_FILE = "manual_data.csv"
OUTPUT_DIR = "output"
SEO_RESEARCH_DIR = "seo_research"
MAX_JOBS_PER_RUN = 10
ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")


def _write_summary(results, path="run_summary.json"):
    payload = {
        "run_at": datetime.now(timezone.utc).isoformat(),
        "total_jobs": len(results),
        "success_count": sum(x.get("status") == "success" for x in results),
        "failed_count": sum(x.get("status") == "failed" for x in results),
        "skipped_count": sum(x.get("status") in {"skipped", "invalid"} for x in results),
        "results": results,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    return payload


def load_jobs(path=JOBS_FILE):
    """Load and validate the requested queue. No product data is read here."""
    jobs = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        required = {"type", "focus_keyword", "asins"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError(f"{path} must have columns: type,focus_keyword,asins")
        for line_number, row in enumerate(reader, start=2):
            if not any((value or "").strip() for value in row.values()):
                continue
            job_type = (row.get("type") or "").strip().lower()
            keyword = (row.get("focus_keyword") or "").strip()
            asins = [a.strip().upper() for a in (row.get("asins") or "").split(";") if a.strip()]
            errors = []
            if job_type not in {"single", "vs", "list"}:
                errors.append("unknown_job_type")
            if not keyword:
                errors.append("missing_focus_keyword")
            if not asins:
                errors.append("missing_asins")
            invalid_asins = [a for a in asins if not ASIN_RE.fullmatch(a)]
            if invalid_asins:
                errors.append("invalid_asin_format:" + ",".join(invalid_asins))
            if len(set(asins)) != len(asins):
                errors.append("duplicate_asins_in_job")
            if job_type == "single" and len(asins) != 1:
                errors.append("single_requires_exactly_1_asin")
            elif job_type == "vs" and not 2 <= len(asins) <= 3:
                errors.append("vs_requires_2_to_3_asins")
            elif job_type == "list" and not 3 <= len(asins) <= 10:
                errors.append("list_requires_3_to_10_asins")
            jobs.append({
                "type": job_type, "focus_keyword": keyword, "asins": asins,
                "line_number": line_number, "validation_errors": errors,
            })
    return jobs


def load_manual_products(path=MANUAL_DATA_FILE):
    """Load optional, verified product facts. Empty/missing files mean no overrides."""
    products = {}
    try:
        if not os.path.exists(path) or os.path.getsize(path) == 0:
            print("  MANUAL DATA: no manual overrides; jobs.csv will use independent product research.")
            return products
        with open(path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            required = {"asin", "title"}
            if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
                print(f"  MANUAL DATA WARNING: {path} has no valid header; ignoring it and continuing with Amazon research.")
                return products
            for row in reader:
                asin = (row.get("asin") or "").strip().upper()
                title = (row.get("title") or "").strip()
                if not asin:
                    continue
                if not ASIN_RE.fullmatch(asin):
                    print(f"  MANUAL DATA WARNING: invalid ASIN format '{asin}', ignoring row.")
                    continue
                if not title:
                    print(f"  MANUAL DATA WARNING: {asin} has no title, ignoring row.")
                    continue
                raw_features = (row.get("features") or "").strip()
                features = [x.strip() for x in raw_features.split("|") if x.strip()]
                url = (row.get("url") or "").strip() or f"https://www.amazon.com/dp/{asin}"
                if not re.match(r"^https://(www\.)?amazon\.com/", url, re.I):
                    print(f"  MANUAL DATA WARNING: {asin} URL must be an Amazon.com URL; using its ASIN URL.")
                    url = f"https://www.amazon.com/dp/{asin}"
                products[asin] = Product(
                    asin=asin, title=title,
                    price=(row.get("price") or "").strip() or None,
                    rating=(row.get("rating") or "").strip() or None,
                    review_count=(row.get("review_count") or "").strip() or None,
                    image_url=(row.get("image_url") or "").strip() or None,
                    features=features, url=url, ok=True, error=None,
                )
    except (OSError, csv.Error, UnicodeError) as exc:
        print(f"  MANUAL DATA WARNING: could not read {path} ({exc}); continuing without overrides.")
        return {}
    return products


def get_product(asin, manual_products, product_cache=None):
    """Use this agent's own manual facts, then its independent Amazon page research."""
    if product_cache is not None and asin in product_cache:
        cached_product = product_cache[asin]
        print(f"    REUSING CACHED PRODUCT DATA for {asin} ({cached_product.source or 'manual'}).")
        return cached_product, cached_product.source or "manual" if cached_product.ok else "failed"
    if asin in manual_products:
        print(f"    USING MANUAL DATA: {manual_products[asin].title[:60]}...")
        product = manual_products[asin]
        if product_cache is not None:
            product_cache[asin] = product
        return product, "manual"
    product = scrape_asin(asin)
    if product_cache is not None:
        product_cache[asin] = product
    if product.ok:
        print(f"    PRODUCT RESEARCH SUCCEEDED via {product.source or 'amazon_scraper'}: {product.title[:60]}...")
        return product, product.source or "scraped"
    print(f"    RESEARCH FAILED ({product.error}); no verified manual facts found for {asin}.")
    return product, "failed"


def run():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    os.makedirs(SEO_RESEARCH_DIR, exist_ok=True)
    summary = []
    try:
        jobs = load_jobs()
    except (OSError, ValueError, csv.Error) as exc:
        summary.append({"status": "failed", "reason": f"jobs_csv_error: {exc}"})
        _write_summary(summary)
        print(f"ERROR: {exc}")
        return 1

    if not jobs:
        summary.append({"status": "failed", "reason": "jobs_csv_empty"})
        _write_summary(summary)
        print("ERROR: jobs.csv contains no jobs.")
        return 1

    if len(jobs) > MAX_JOBS_PER_RUN:
        for job in jobs[MAX_JOBS_PER_RUN:]:
            summary.append({
                "status": "skipped", "line_number": job["line_number"],
                "reason": f"run_limit_exceeded_max_{MAX_JOBS_PER_RUN}",
                "focus_keyword": job["focus_keyword"], "asins": job["asins"],
            })
        jobs = jobs[:MAX_JOBS_PER_RUN]
        print(f"WARNING: jobs.csv has more than {MAX_JOBS_PER_RUN} jobs; excess rows are reported as skipped.")

    manual_products = load_manual_products()
    if manual_products:
        print(f"Loaded optional manual facts for {len(manual_products)} ASIN(s).")

    product_cache = {}
    for idx, job in enumerate(jobs, start=1):
        job_type, keyword, asins = job["type"], job["focus_keyword"], job["asins"]
        print(f"\n=== Job {idx}/{len(jobs)} (CSV line {job['line_number']}): {job_type} '{keyword}' {asins} ===")
        if job["validation_errors"]:
            summary.append({
                "job": idx, "line_number": job["line_number"], "status": "invalid",
                "reason": ";".join(job["validation_errors"]), "focus_keyword": keyword, "asins": asins,
            })
            print("  INVALID JOB: " + "; ".join(job["validation_errors"]))
            continue

        try:
            seo_research = research_keyword(keyword, market="US")
            research_slug = re.sub(r"[^a-z0-9]+", "-", keyword.lower()).strip("-")[:48] or f"job-{idx}"
            research_filename = f"{idx:02d}_{research_slug}.json"
            research_path = os.path.join(SEO_RESEARCH_DIR, research_filename)
            with open(research_path, "w", encoding="utf-8") as f:
                json.dump(seo_research, f, indent=2, ensure_ascii=False)
            print(f"  SEO RESEARCH: {len(seo_research.get('observed_suggestions', []))} suggestions from {', '.join(seo_research.get('sources_used', [])) or 'no sources'}.")
        except Exception as exc:
            print(f"  SEO RESEARCH WARNING: {exc}")
            seo_research = {
                "seed_keyword": keyword, "seed_intent": "mixed_or_unclear",
                "observed_suggestions": [], "question_queries": [], "commercial_queries": [],
                "sources_used": [], "research_status": "failed",
                "source_errors": [{"error": str(exc)[:240]}],
                "metrics": {"search_volume": None, "keyword_difficulty": None, "cpc": None,
                            "note": "No verified keyword metrics available; do not invent them."},
            }
            research_filename = None

        products, sources = [], {}
        for asin in asins:
            print(f"  Retrieving {asin} ...")
            product, source = get_product(asin, manual_products, product_cache)
            products.append(product)
            sources[asin] = source
            if source in {"scraped", "amazon_playwright", "firecrawl"}:
                time.sleep(2)

        skipped_asins = [p.asin for p in products if not p.ok]
        all_products = list(products)
        product_diagnostics = {p.asin: (p.diagnostics or {"error": p.error}) for p in all_products}
        if job_type == "list":
            products = [p for p in products if p.ok]
            if len(products) < 3:
                summary.append({
                    "job": idx, "line_number": job["line_number"], "status": "failed",
                    "reason": "insufficient_product_data", "asins": asins,
                    "skipped_asins": skipped_asins, "sources": sources,
                    "product_diagnostics": product_diagnostics,
                    "seo_research_file": research_filename,
                })
                continue
        elif not all(p.ok for p in products):
            summary.append({
                "job": idx, "line_number": job["line_number"], "status": "failed",
                "reason": "missing_product_data", "asins": asins,
                "skipped_asins": skipped_asins, "sources": sources,
                "product_diagnostics": product_diagnostics,
                "seo_research_file": research_filename,
            })
            continue

        provider_event_start = len(get_provider_events())
        try:
            if job_type == "single":
                article = generate_single_article(products[0], keyword, seo_research)
            elif job_type == "list":
                article = generate_list_article(products, keyword, seo_research)
            else:
                article = generate_vs_article(products, keyword, seo_research)
            seo_audit = audit_article(article["title"], article["html"], keyword, job_type)
            seo_research["article_audit"] = seo_audit
            seo_research["seo_metadata"] = {
                "title": seo_audit["seo_title"],
                "meta_description_draft": seo_audit["meta_description_draft"],
                "suggested_slug": seo_audit["suggested_slug"],
            }
            if not research_filename:
                research_slug = re.sub(r"[^a-z0-9]+", "-", keyword.lower()).strip("-")[:48] or f"job-{idx}"
                research_filename = f"{idx:02d}_{research_slug}.json"
            with open(os.path.join(SEO_RESEARCH_DIR, research_filename), "w", encoding="utf-8") as f:
                json.dump(seo_research, f, indent=2, ensure_ascii=False)
            if seo_audit.get("warnings"):
                print("  SEO QA WARNINGS: " + " | ".join(seo_audit["warnings"]))
            filename = safe_filename(article["title"], idx)
            out_path = os.path.join(OUTPUT_DIR, filename)
            image_urls = [p.image_url for p in products if p.image_url]
            if job_type == "list":
                image_urls = image_urls[:1]
            html_to_docx(article["title"], article["html"], out_path, image_urls)
            summary.append({
                "job": idx, "line_number": job["line_number"], "status": "success",
                "file": filename, "title": article["title"], "sources": sources,
                "product_diagnostics": product_diagnostics,
                "llm_provider_events": get_provider_events(provider_event_start),
                "seo_research_file": research_filename, "seo_audit": seo_audit,
                **({"word_count": article.get("word_count"), "skipped_asins": skipped_asins}
                   if job_type == "list" else {}),
            })
            print(f"  SAVED: {out_path}")
        except Exception as exc:
            print(f"  FAILED: {exc}")
            summary.append({
                "job": idx, "line_number": job["line_number"], "status": "failed",
                "reason": f"generation_or_save_error: {exc}", "sources": sources,
                "product_diagnostics": product_diagnostics,
                "llm_provider_events": get_provider_events(provider_event_start),
                "seo_research_file": research_filename,
            })

    payload = _write_summary(summary)
    print("\n=== RUN SUMMARY ===")
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    if payload["failed_count"] or payload["skipped_count"] or payload["success_count"] == 0:
        print("\nERROR: One or more jobs did not complete. Successful documents remain available as artifacts.")
        return 1
    print(f"\nSUCCESS: all {payload['success_count']} job(s) generated.")
    return 0


if __name__ == "__main__":
    sys.exit(run())
