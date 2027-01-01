"""
Independent SEO research for the Amazon Article Agent.

Collects live US autocomplete suggestions from Google, Bing, and Amazon.
These are search-language signals, NOT search-volume or keyword-difficulty data.
No other agent, repository, project folder, or paid SEO API is used.
"""
import json
import re
import time
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup

TIMEOUT = 8
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
MAX_SUGGESTIONS = 60


def _clean(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _google_suggest(query):
    url = "https://suggestqueries.google.com/complete/search"
    response = requests.get(
        url, params={"client": "firefox", "q": query, "gl": "us", "hl": "en"},
        headers=HEADERS, timeout=TIMEOUT,
    )
    response.raise_for_status()
    data = response.json()
    return data[1] if isinstance(data, list) and len(data) > 1 else []


def _bing_suggest(query):
    response = requests.get(
        "https://api.bing.com/osjson.aspx", params={"query": query, "language": "en-US"},
        headers=HEADERS, timeout=TIMEOUT,
    )
    response.raise_for_status()
    data = response.json()
    return data[1] if isinstance(data, list) and len(data) > 1 else []


def _amazon_suggest(query):
    response = requests.get(
        "https://completion.amazon.com/search/complete",
        params={"method": "completion", "mkt": "1", "search-alias": "aps", "q": query},
        headers=HEADERS, timeout=TIMEOUT,
    )
    response.raise_for_status()
    text = response.text.strip()
    # Amazon may return JSON or JSONP depending on the edge response.
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1]
    elif "(" in text and text.endswith(")"):
        text = text[text.find("(") + 1:-1]
    data = json.loads(text)
    return data[1] if isinstance(data, list) and len(data) > 1 else []


SOURCES = (
    ("Google US autocomplete", _google_suggest),
    ("Bing US autosuggest", _bing_suggest),
    ("Amazon US autocomplete", _amazon_suggest),
)


def classify_intent(query):
    q = _clean(query).lower()
    if re.search(r"\b(vs|versus|compare|comparison|alternative|alternatives|review|reviews)\b", q):
        return "commercial_investigation"
    if re.search(r"\b(best|top|recommended|under \$?\d+|buy|for sale|deal|cheap)\b", q):
        return "commercial_investigation" if "best" in q or "top" in q else "transactional"
    if re.match(r"^(how|what|why|when|where|which|who|is|are|does|do|can|should|will)\b", q):
        return "informational"
    if re.search(r"\b(brand|model|manual|customer service)\b", q):
        return "navigational"
    return "mixed_or_unclear"


def _is_question(query):
    return bool(re.match(
        r"^(how|what|why|when|where|which|who|is|are|does|do|can|should|will)\b",
        _clean(query).lower(),
    ))


def research_keyword(seed, market="US"):
    """Collect independent autocomplete evidence for one user-supplied seed keyword."""
    seed = _clean(seed)
    if not seed:
        raise ValueError("A non-empty seed keyword is required.")
    if market.upper() != "US":
        raise ValueError("This research module currently targets the US market.")

    query_variants = [
        seed,
        f"best {seed}",
        f"{seed} vs",
        f"how to choose {seed}",
        f"{seed} for",
    ]
    observations = []
    errors = []
    seen = set()

    for query in query_variants:
        for source_name, fetcher in SOURCES:
            try:
                suggestions = fetcher(query)
                for suggestion in suggestions or []:
                    phrase = _clean(suggestion)
                    key = phrase.casefold()
                    if not phrase or key in seen:
                        continue
                    seen.add(key)
                    observations.append({
                        "keyword": phrase,
                        "source": source_name,
                        "trigger_query": query,
                        "intent": classify_intent(phrase),
                        "is_question": _is_question(phrase),
                    })
            except Exception as exc:
                errors.append({
                    "source": source_name,
                    "query": query,
                    "error": f"{type(exc).__name__}: {exc}"[:240],
                })
            time.sleep(0.15)

    # Keep source diversity visible; repeated queries do not inflate counts.
    observations = observations[:MAX_SUGGESTIONS]
    questions = [x for x in observations if x["is_question"]]
    commercial = [
        x for x in observations
        if x["intent"] in ("commercial_investigation", "transactional")
    ]
    sources_used = sorted({x["source"] for x in observations})

    return {
        "researched_at": datetime.now(timezone.utc).isoformat(),
        "market": "United States",
        "seed_keyword": seed,
        "seed_intent": classify_intent(seed),
        "observed_suggestions": observations,
        "question_queries": [x["keyword"] for x in questions[:15]],
        "commercial_queries": [x["keyword"] for x in commercial[:20]],
        "sources_used": sources_used,
        "source_errors": errors,
        "metrics": {
            "search_volume": None,
            "keyword_difficulty": None,
            "cpc": None,
            "note": (
                "Autocomplete suggestions indicate observed search phrasing only. "
                "They do not establish monthly search volume, ranking difficulty, "
                "CPC, or demand magnitude."
            ),
        },
        "research_status": (
            "signals_found" if observations else
            "partial" if errors else "no_suggestions"
        ),
    }



def audit_article(title, html, focus_keyword, job_type="single"):
    """Create a transparent on-page SEO checklist; warnings never fabricate facts."""
    soup = BeautifulSoup(html or "", "html.parser")
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()
    words = re.findall(r"\b[\w'-]+\b", text)
    keyword = _clean(focus_keyword)
    keyword_count = len(re.findall(re.escape(keyword), text, flags=re.IGNORECASE)) if keyword else 0
    title_has_keyword = bool(keyword and re.search(re.escape(keyword), title or "", re.IGNORECASE))
    h1_count = len(soup.find_all("h1"))
    h2_count = len(soup.find_all("h2"))
    h3_count = len(soup.find_all("h3"))
    intro = soup.find("p")
    intro_text = _clean(intro.get_text(" ", strip=True)) if intro else ""
    intro_has_keyword = bool(keyword and re.search(re.escape(keyword), intro_text, re.IGNORECASE))
    warnings = []
    has_faq = bool(re.search(r"\\b(?:faqs?|frequently asked questions)\\b", text, re.IGNORECASE))

    if not title_has_keyword:
        warnings.append("SEO title does not contain the exact focus keyword phrase.")
    if len(title or "") > 60:
        warnings.append("SEO title exceeds 60 characters.")
    if h1_count != 1:
        warnings.append(f"Expected exactly one H1; found {h1_count}.")
    if h2_count < 3:
        warnings.append("Add more useful H2 sections to improve content structure.")
    if not intro_has_keyword:
        warnings.append("Opening paragraph does not contain the focus keyword.")
    if not has_faq:
        warnings.append("No FAQ section detected; add a clearly labelled FAQs or Frequently Asked Questions section.")
    if job_type in ("single", "vs") and len(words) < 800:
        warnings.append(f"Article is short ({len(words)} words); review depth against search intent.")
    if keyword and len(words) and keyword_count / len(words) > 0.025:
        warnings.append("Focus keyword repetition may be excessive; review for natural language.")

    meta_source = intro_text or text
    if keyword and keyword.lower() not in meta_source.lower():
        meta_source = f"{keyword} — {meta_source}"
    meta_description = meta_source[:157].rsplit(" ", 1)[0].rstrip(" ,;:-") if len(meta_source) > 160 else meta_source
    slug = re.sub(r"[^a-z0-9]+", "-", keyword.lower()).strip("-")[:70]

    return {
        "focus_keyword": keyword,
        "seo_title": title or "",
        "seo_title_length": len(title or ""),
        "meta_description_draft": meta_description,
        "meta_description_length": len(meta_description),
        "suggested_slug": slug,
        "word_count": len(words),
        "focus_keyword_occurrences": keyword_count,
        "focus_keyword_density_percent": round(keyword_count / len(words) * 100, 2) if words else 0,
        "heading_counts": {"h1": h1_count, "h2": h2_count, "h3": h3_count},
        "checks": {
            "title_contains_focus_keyword": title_has_keyword,
            "opening_paragraph_contains_focus_keyword": intro_has_keyword,
            "exactly_one_h1": h1_count == 1,
            "has_faq_section": bool(re.search(r"\bFAQs?\b", text, re.IGNORECASE)),
        },
        "warnings": warnings,
    }


def format_research_brief(research):
    if not research:
        return "No live keyword research was available. Do not invent keyword metrics."
    suggestions = research.get("observed_suggestions", [])
    lines = [
        "INDEPENDENT US KEYWORD RESEARCH (autocomplete observations)",
        f"Primary keyword supplied in jobs.csv: {research.get('seed_keyword')}",
        f"Likely intent: {research.get('seed_intent')}",
        f"Research status: {research.get('research_status')}",
        "Observed related phrases (use only when relevant):",
    ]
    lines.extend(f"- {item['keyword']} [intent: {item['intent']}; source: {item['source']}]"
                 for item in suggestions[:30])
    questions = research.get("question_queries", [])
    lines.append("Observed question-style searches:")
    lines.extend(f"- {q}" for q in questions[:12])
    lines.append(
        "Metrics unavailable: do not invent search volume, keyword difficulty, CPC, "
        "traffic, ranking positions, or trend direction. Suggestions are not volume data."
    )
    lines.append(
        "SEO writing direction: satisfy the seed keyword's intent first; incorporate "
        "closely related observed phrases naturally; use real question queries to shape "
        "FAQs and headings; omit irrelevant suggestions rather than forcing them."
    )
    return "\n".join(lines)
