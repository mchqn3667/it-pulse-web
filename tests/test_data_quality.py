import json
import sys
from datetime import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))

import etl_pipeline as etl  # noqa: E402

ALLOWED_CATEGORIES = {"job_market", "tech_innovation", "industry_trend"}
ALLOWED_DOMAINS = set(etl.DOMAINS)


def test_articles_json_integrity() -> None:
    articles_path = ROOT_DIR / "data" / "articles.json"
    assert articles_path.exists(), "data/articles.json must exist"

    payload = json.loads(articles_path.read_text(encoding="utf-8"))
    datetime.fromisoformat(payload["updated_at"].replace("Z", "+00:00"))
    assert isinstance(payload.get("market_pulse_note"), str) and payload["market_pulse_note"].strip()

    articles = payload.get("articles")
    assert isinstance(articles, list) and len(articles) > 0, "articles list must not be empty"
    assert payload.get("total_articles") == len(articles)

    seen_ids: set[str] = set()
    seen_urls: set[str] = set()

    for art in articles:
        art_id = art.get("id", "")
        raw_url = art.get("url", "")
        norm_url = etl.normalize_url(raw_url)

        assert isinstance(art_id, str) and len(art_id) == 12
        assert art_id not in seen_ids, f"Duplicate article id: {art_id}"
        seen_ids.add(art_id)

        assert norm_url, f"Invalid URL: {raw_url}"
        assert norm_url not in seen_urls, f"Duplicate normalized URL: {norm_url}"
        seen_urls.add(norm_url)

        assert isinstance(art.get("title"), str) and len(art["title"].strip()) >= 5
        assert isinstance(art.get("summary"), str) and len(art["summary"].strip()) >= 20
        assert art.get("category") in ALLOWED_CATEGORIES
        assert art.get("domain") in ALLOWED_DOMAINS
        assert isinstance(art.get("relevance_score"), int) and 1 <= art["relevance_score"] <= 10
        assert isinstance(art.get("tags"), list) and 1 <= len(art["tags"]) <= 4


def test_metrics_json_integrity() -> None:
    metrics_path = ROOT_DIR / "data" / "metrics.json"
    assert metrics_path.exists(), "data/metrics.json must exist"

    metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    datetime.fromisoformat(metrics["last_run"].replace("Z", "+00:00"))
    assert metrics.get("engine") in {"ollama", "gemini"}
    assert isinstance(metrics.get("raw_collected"), int) and metrics["raw_collected"] >= 0
    assert isinstance(metrics.get("duplicates_removed"), int) and metrics["duplicates_removed"] >= 0
    assert isinstance(metrics.get("saved_articles"), int) and metrics["saved_articles"] > 0
    assert isinstance(metrics.get("execution_seconds"), (int, float)) and metrics["execution_seconds"] >= 0
    assert isinstance(metrics.get("failed_sources"), list)


def test_smart_deduplication_helpers() -> None:
    clean = etl.normalize_url("https://Example.com/post/123/?utm_source=x&utm_medium=y&id=5#top")
    assert clean == "https://example.com/post/123?id=5"

    t1 = etl.normalize_title("OpenAI launches GPT-5 for developers!")
    t2 = etl.normalize_title("OpenAI launches GPT-5 for developers")
    assert etl.is_duplicate_title(t1, [t2])
