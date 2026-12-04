#!/usr/bin/env python3
"""IT Pulse Radar - Hybrid AI ETL Pipeline (Python 3.11+)."""

from __future__ import annotations

import argparse
import email.utils
import hashlib
import html
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import feedparser
import requests
from google import genai
from google.genai import types
from pydantic import BaseModel, Field, ValidationError

DEFAULT_RSS_FEEDS = [
    "https://hnrss.org/frontpage?points=100",
    "https://dev.to/feed/tag/backend",
    "https://dev.to/feed/tag/ai",
]
DEFAULT_KEYWORDS = [
    "Backend",
    "Data Engineering",
    "AI Agent",
    "Python",
    "C++",
    "Fresher/Intern IT Việt Nam",
]
OLLAMA_BASE_URL = "http://127.0.0.1:11434"
OLLAMA_MODEL = "qwen3.5:4b"
GEMINI_SEARCH_MODEL = "gemini-3.8-flash"
GEMINI_CURATION_MODEL = "gemini-3.5-flash-lite"
MAX_CANDIDATES = 32
MAX_ARTICLES = 25


class CuratedItemLLM(BaseModel):
    title: str = Field(..., min_length=5, max_length=200)
    summary: str = Field(..., min_length=20, max_length=700)
    category: Literal["job_market", "tech_innovation", "industry_trend"]
    tags: list[str] = Field(..., min_length=1, max_length=4)
    relevance_score: int = Field(..., ge=1, le=10)


class Article(CuratedItemLLM):
    id: str = Field(..., min_length=12, max_length=12)
    source_name: str
    url: str
    published_at: str


class NewsFeed(BaseModel):
    updated_at: str
    total_articles: int
    market_pulse_note: str
    articles: list[Article]


def normalize_url(raw_url: str) -> str:
    url = raw_url.strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    clean = parsed._replace(scheme=parsed.scheme.lower(), netloc=parsed.netloc.lower(), fragment="")
    return clean.geturl().rstrip("/") or clean.geturl()


def article_id_from_url(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]


def clean_html(text: str) -> str:
    no_tags = re.sub(r"<[^>]+>", " ", html.unescape(text or ""))
    return re.sub(r"\s+", " ", no_tags).strip()


def to_iso_utc(raw_date: str | None) -> str:
    if raw_date:
        try:
            dt = email.utils.parsedate_to_datetime(raw_date)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (TypeError, ValueError):
            try:
                dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                pass
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_sources(repo_dir: Path) -> tuple[list[str], list[str]]:
    sources_path = repo_dir / "data" / "sources.json"
    if not sources_path.exists():
        return list(DEFAULT_RSS_FEEDS), list(DEFAULT_KEYWORDS)
    try:
        data = json.loads(sources_path.read_text(encoding="utf-8"))
        feeds = [u.strip() for u in data.get("rss_feeds", []) if isinstance(u, str) and normalize_url(u)]
        keywords = [k.strip() for k in data.get("keywords", []) if isinstance(k, str) and k.strip()]
        return feeds or list(DEFAULT_RSS_FEEDS), keywords or list(DEFAULT_KEYWORDS)
    except (OSError, json.JSONDecodeError):
        return list(DEFAULT_RSS_FEEDS), list(DEFAULT_KEYWORDS)


def extract_json_array(text: str) -> list[dict[str, Any]]:
    match = re.search(r"\[.*\]", text, re.DOTALL)
    if not match:
        return []
    try:
        parsed = json.loads(match.group(0))
        return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        return []


def collect_gemini_search(client: genai.Client | None, keywords: list[str]) -> list[dict[str, str]]:
    if client is None:
        return []
    kw_text = ", ".join(keywords)
    prompt = (
        f"Tìm tối đa 8 tin tức mới nhất (ưu tiên 7 ngày qua) về thị trường việc làm IT Việt Nam, "
        f"cơ hội Fresher/Intern IT và đổi mới công nghệ xoay quanh các từ khóa: {kw_text}. "
        f"Trả về duy nhất một JSON array các object gồm: title, url, source_name, published_at (ISO 8601), snippet. "
        f"Chỉ đưa URL thật từ kết quả tìm kiếm, không bịa URL."
    )
    try:
        resp = client.models.generate_content(
            model=GEMINI_SEARCH_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                temperature=0.2,
            ),
        )
        items: list[dict[str, str]] = []
        for row in extract_json_array(resp.text or ""):
            url = normalize_url(str(row.get("url", "")))
            title = clean_html(str(row.get("title", "")))
            if url and title:
                items.append({
                    "title": title,
                    "url": url,
                    "source_name": clean_html(str(row.get("source_name") or urlparse(url).netloc)),
                    "published_at": to_iso_utc(str(row.get("published_at", ""))),
                    "raw_content": clean_html(str(row.get("snippet", ""))),
                })
        return items
    except Exception:
        return []


def collect_rss(feeds: list[str]) -> list[dict[str, str]]:
    collected: list[dict[str, str]] = []
    headers = {"User-Agent": "IT-Pulse-Radar/1.0"}
    for feed_url in feeds:
        try:
            resp = requests.get(feed_url, headers=headers, timeout=15)
            resp.raise_for_status()
            parsed = feedparser.parse(resp.content)
            feed_title = clean_html(getattr(parsed.feed, "title", "") or urlparse(feed_url).netloc)
            for entry in parsed.entries[:10]:
                url = normalize_url(getattr(entry, "link", ""))
                title = clean_html(getattr(entry, "title", ""))
                if not url or not title:
                    continue
                summary = clean_html(getattr(entry, "summary", "") or getattr(entry, "description", ""))
                pub = getattr(entry, "published", None) or getattr(entry, "updated", None)
                collected.append({
                    "title": title,
                    "url": url,
                    "source_name": feed_title[:60],
                    "published_at": to_iso_utc(pub),
                    "raw_content": summary[:1000],
                })
        except Exception:
            continue
    return collected


def is_ollama_available() -> bool:
    try:
        resp = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=2)
        return resp.ok
    except requests.RequestException:
        return False


def build_curation_prompt(item: dict[str, str], keywords: list[str]) -> str:
    return (
        "Bạn là biên tập viên kỹ thuật cho cổng tin tức IT Pulse Radar dành cho kỹ sư phần mềm và sinh viên IT Việt Nam.\n"
        f"Từ khóa trọng tâm: {', '.join(keywords)}.\n"
        "Hãy biên tập bài viết sau sang tiếng Việt tự nhiên, chính xác về thuật ngữ kỹ thuật:\n"
        f"- Tiêu đề gốc: {item['title']}\n"
        f"- Nguồn: {item['source_name']}\n"
        f"- Nội dung tóm tắt gốc: {item['raw_content'] or 'Không có mô tả thêm'}\n\n"
        "Yêu cầu:\n"
        "1. title: Dịch/viết lại tiêu đề tiếng Việt súc tích, rõ trọng tâm kỹ thuật hoặc thị trường.\n"
        "2. summary: Viết 2-3 câu tiếng Việt nêu rõ tác động kỹ thuật hoặc cơ hội nghề nghiệp.\n"
        "3. category: Chọn đúng 1 trong 3 giá trị: job_market, tech_innovation, industry_trend.\n"
        "4. tags: Tối đa 4 thẻ ngắn gọn liên quan nhất.\n"
        "5. relevance_score: Số nguyên 1-10 đánh giá mức độ liên quan với từ khóa trọng tâm và kỹ sư IT Việt Nam."
    )


def curate_with_ollama(item: dict[str, str], keywords: list[str]) -> CuratedItemLLM | None:
    payload = {
        "model": OLLAMA_MODEL,
        "messages": [{"role": "user", "content": build_curation_prompt(item, keywords)}],
        "stream": False,
        "format": CuratedItemLLM.model_json_schema(),
        "keep_alive": "3m",
        "options": {"num_ctx": 8192, "temperature": 0.1},
    }
    try:
        resp = requests.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload, timeout=60)
        resp.raise_for_status()
        content = resp.json().get("message", {}).get("content", "")
        curated = CuratedItemLLM.model_validate_json(content)
        curated.tags = [t.strip() for t in curated.tags if t.strip()][:4] or ["IT"]
        return curated
    except (requests.RequestException, ValidationError, ValueError):
        return None


def curate_with_gemini(client: genai.Client, item: dict[str, str], keywords: list[str]) -> CuratedItemLLM | None:
    try:
        resp = client.models.generate_content(
            model=GEMINI_CURATION_MODEL,
            contents=build_curation_prompt(item, keywords),
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=CuratedItemLLM,
                temperature=0.1,
            ),
        )
        if not resp.text:
            return None
        curated = CuratedItemLLM.model_validate_json(resp.text)
        curated.tags = [t.strip() for t in curated.tags if t.strip()][:4] or ["IT"]
        return curated
    except (ValidationError, Exception):
        return None


def build_market_pulse_note(articles: list[Article]) -> str:
    if not articles:
        return "Chưa ghi nhận tín hiệu nổi bật mới trong phiên thu thập hôm nay."
    top_tags: list[str] = []
    for art in articles[:6]:
        for tag in art.tags:
            if tag not in top_tags:
                top_tags.append(tag)
            if len(top_tags) >= 4:
                break
        if len(top_tags) >= 4:
            break
    focus = ", ".join(top_tags) if top_tags else "Backend, AI Agent"
    return (
        f"Ghi nhận {len(articles)} tin nổi bật xoay quanh {focus}; "
        f"dẫn đầu là \"{articles[0].title}\"."
    )


def atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_suffix(".json.tmp")
    data = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with tmp_path.open("w", encoding="utf-8") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, target)


def publish_changes(repo_dir: Path) -> None:
    rel_file = "data/articles.json"
    subprocess.run(["git", "add", rel_file], cwd=repo_dir, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    diff = subprocess.run(["git", "diff", "--cached", "--quiet", "--", rel_file], cwd=repo_dir)
    if diff.returncode == 0:
        return
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    subprocess.run(
        ["git", "commit", "-m", f"chore(data): update IT pulse news ({stamp})"],
        cwd=repo_dir,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    subprocess.run(["git", "push"], cwd=repo_dir, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def main() -> int:
    parser = argparse.ArgumentParser(description="IT Pulse Radar ETL Pipeline")
    parser.add_argument("--publish", action="store_true", help="Git add, commit and push updated articles.json")
    args = parser.parse_args()

    repo_dir = Path(os.environ.get("WEB_REPO_DIR") or Path(__file__).resolve().parent.parent).resolve()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    gemini_client = genai.Client(api_key=api_key) if api_key else None

    use_ollama = is_ollama_available()
    if not use_ollama and gemini_client is None:
        print("Error: Neither local Ollama (127.0.0.1:11434) nor GEMINI_API_KEY is available.", file=sys.stderr)
        return 1

    engine_name = f"ollama/{OLLAMA_MODEL}" if use_ollama else f"gemini/{GEMINI_CURATION_MODEL}"
    feeds, keywords = load_sources(repo_dir)

    raw_candidates = collect_gemini_search(gemini_client, keywords) + collect_rss(feeds)
    deduped: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for item in raw_candidates:
        url = normalize_url(item.get("url", ""))
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        item["url"] = url
        deduped.append(item)
        if len(deduped) >= MAX_CANDIDATES:
            break

    if not deduped:
        print("Error: No candidate articles collected from Search Grounding or RSS feeds.", file=sys.stderr)
        return 1

    curated_articles: list[Article] = []
    for item in deduped:
        curated = (
            curate_with_ollama(item, keywords)
            if use_ollama
            else curate_with_gemini(gemini_client, item, keywords)  # type: ignore[arg-type]
        )
        if curated is None or curated.relevance_score < 6:
            continue
        curated_articles.append(
            Article(
                id=article_id_from_url(item["url"]),
                title=curated.title,
                summary=curated.summary,
                category=curated.category,
                tags=curated.tags[:4],
                relevance_score=curated.relevance_score,
                source_name=item["source_name"],
                url=item["url"],
                published_at=item["published_at"],
            )
        )

    curated_articles.sort(key=lambda a: (a.relevance_score, a.published_at), reverse=True)
    curated_articles = curated_articles[:MAX_ARTICLES]

    if not curated_articles:
        print("Error: All collected items were filtered out (relevance_score < 6 or curation failed).", file=sys.stderr)
        return 1

    feed = NewsFeed(
        updated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        total_articles=len(curated_articles),
        market_pulse_note=build_market_pulse_note(curated_articles),
        articles=curated_articles,
    )

    output_path = repo_dir / "data" / "articles.json"
    atomic_write_json(output_path, feed.model_dump())

    if args.publish:
        publish_changes(repo_dir)

    top_titles = " | ".join(a.title for a in curated_articles[:3])
    print("Status: OK")
    print(f"Engine: {engine_name}")
    print(f"Saved: {len(curated_articles)} articles -> {output_path}")
    print(f"Top 3: {top_titles}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ETL failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
