#!/usr/bin/env python3
"""Tech & Design Pulse Radar - Multi-Domain Parallel Hybrid AI ETL Pipeline (Python 3.11+)."""

from __future__ import annotations

import argparse
import concurrent.futures
import difflib
import email.utils
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, get_args
from urllib.parse import parse_qsl, urlencode, urlparse

import feedparser
import requests
from bs4 import BeautifulSoup
from google import genai
from google.genai import types
from pydantic import BaseModel, Field, ValidationError

DomainName = Literal[
    "IT & AI",
    "Vi mạch",
    "Điện",
    "Cơ khí",
    "Hàng không",
    "Thiết kế đồ họa",
]
DOMAINS: tuple[DomainName, ...] = get_args(DomainName)

LINKEDIN_DOMAIN_QUERIES: dict[DomainName, str] = {
    "IT & AI": "Software Engineer AI",
    "Vi mạch": "Semiconductor IC Design FPGA",
    "Điện": "Electrical Power Engineer",
    "Cơ khí": "Mechanical Robotics CAD",
    "Hàng không": "Aerospace Avionics Engineer",
    "Thiết kế đồ họa": "Graphic UI UX Designer",
}

TOPDEV_JOBS_API = "https://api.topdev.vn/td/v2/jobs/search/v2?page=1&limit=15"
ITVIEC_GNEWS_RSS = (
    'https://news.google.com/rss/search?q=site:itviec.com+OR+"thị+trường+việc+làm+IT"+OR+"báo+cáo+lương"'
    "&hl=vi&gl=VN&ceid=VN:vi"
)
REMOTEOK_API = "https://remoteok.com/api"
HN_WHOS_HIRING_RSS = "https://hnrss.org/whoishiring/jobs"

DEFAULT_DOMAIN_SOURCES: dict[str, dict[str, list[str]]] = {
    "IT & AI": {
        "rss_feeds": [
            "https://hnrss.org/frontpage?points=100",
            "https://dev.to/feed/tag/backend",
            "https://dev.to/feed/tag/ai",
        ],
        "keywords": ["Backend", "Data Engineering", "AI Agent", "Python", "C++", "Fresher/Intern IT Việt Nam"],
    },
    "Vi mạch": {
        "rss_feeds": [
            "https://semiwiki.com/feed/",
            "https://www.eetimes.com/feed/",
            "https://chipsandcheese.com/feed/",
        ],
        "keywords": ["ASIC", "FPGA", "RTL", "Verilog", "RISC-V", "Semiconductor", "EDA", "TSMC"],
    },
    "Điện": {
        "rss_feeds": [
            "https://spectrum.ieee.org/feeds/topic/energy.rss",
            "https://electrical-engineering-portal.com/feed",
            "https://www.controleng.com/feed/",
        ],
        "keywords": ["Power Electronics", "Smart Grid", "PLC", "SCADA", "Embedded", "EV Battery", "PCB"],
    },
    "Cơ khí": {
        "rss_feeds": [
            "https://spectrum.ieee.org/feeds/topic/robotics.rss",
            "https://hackaday.com/blog/feed/",
            "https://www.therobotreport.com/feed/",
        ],
        "keywords": ["CAD", "FEA", "CNC", "Additive Manufacturing", "Digital Twin", "Robotics", "Actuator"],
    },
    "Hàng không": {
        "rss_feeds": [
            "https://aerospaceamerica.aiaa.org/feed/",
            "https://simpleflying.com/feed/",
            "https://spacenews.com/feed/",
        ],
        "keywords": ["Aerospace", "Avionics", "Propulsion", "UAV", "eVTOL", "Jet Engine", "Aerodynamics", "Airbus", "Boeing", "MRO"],
    },
    "Thiết kế đồ họa": {
        "rss_feeds": [
            "https://www.smashingmagazine.com/feed/",
            "https://www.creativebloq.com/feeds/all",
            "https://www.itsnicethat.com/rss",
        ],
        "keywords": ["Typography", "Branding", "Design System", "Figma", "Motion Design", "3D Rendering", "UI/UX"],
    },
}

OLLAMA_BASE_URL = "http://127.0.0.1:11434"
OLLAMA_MODEL = "qwen3.5:4b"
GEMINI_SEARCH_MODEL = "gemini-3.8-flash"
GEMINI_CURATION_MODEL = "gemini-3.5-flash-lite"
REQUEST_TIMEOUT = 8
MAX_WORKERS = 8
MAX_CANDIDATES_PER_DOMAIN = 8
TOP_PER_DOMAIN = 5
MIN_JOB_MARKET_ARTICLES = 6
TITLE_SIMILARITY_THRESHOLD = 0.82
TRACKING_QUERY_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref"}


class CuratedItemLLM(BaseModel):
    title: str = Field(..., min_length=5, max_length=200)
    summary: str = Field(..., min_length=20, max_length=700)
    category: Literal["job_market", "tech_innovation", "industry_trend"]
    tags: list[str] = Field(..., min_length=1, max_length=4)
    relevance_score: int = Field(..., ge=1, le=10)


class CuratedBatchItemLLM(CuratedItemLLM):
    index: int = Field(..., ge=0)


class CuratedBatchLLM(BaseModel):
    items: list[CuratedBatchItemLLM]


class Article(CuratedItemLLM):
    id: str = Field(..., min_length=12, max_length=12)
    domain: DomainName
    source_name: str
    url: str
    published_at: str


class NewsFeed(BaseModel):
    updated_at: str
    total_articles: int
    market_pulse_note: str
    articles: list[Article]


class FailedSource(BaseModel):
    url: str
    error: str


class ETLMetrics(BaseModel):
    last_run: str
    engine: Literal["ollama", "gemini"]
    model: str
    raw_collected: int
    duplicates_removed: int
    saved_articles: int
    execution_seconds: float
    failed_sources: list[FailedSource]


def normalize_url(raw_url: str) -> str:
    url = raw_url.strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    kept_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_QUERY_PARAMS
    ]
    clean_path = parsed.path.rstrip("/")
    clean = parsed._replace(
        scheme=parsed.scheme.lower(),
        netloc=parsed.netloc.lower(),
        path=clean_path,
        query=urlencode(kept_query),
        fragment="",
    )
    return clean.geturl()


def normalize_title(raw_title: str) -> str:
    lowered = clean_html(raw_title).lower()
    no_punct = re.sub(r"[^\w\s]", " ", lowered)
    return re.sub(r"\s+", " ", no_punct).strip()


def is_duplicate_title(norm_title: str, seen_titles: list[str]) -> bool:
    if not norm_title:
        return True
    for existing in seen_titles:
        if difflib.SequenceMatcher(None, norm_title, existing).ratio() >= TITLE_SIMILARITY_THRESHOLD:
            return True
    return False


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


def infer_domain_from_text(text: str, default: DomainName = "IT & AI") -> DomainName:
    lower = text.lower()
    if any(k in lower for k in ("asic", "fpga", "rtl", "verilog", "risc-v", "semiconductor", "ic design")):
        return "Vi mạch"
    if any(k in lower for k in ("power electronics", "smart grid", "plc", "scada", "pcb", "electrical")):
        return "Điện"
    if any(k in lower for k in ("robotics", "cad", "fea", "cnc", "mechanical", "actuator")):
        return "Cơ khí"
    if any(k in lower for k in ("aerospace", "avionics", "propulsion", "uav", "evtol", "aviation")):
        return "Hàng không"
    if any(k in lower for k in ("ui/ux", "figma", "graphic", "branding", "typography", "motion design", "designer")):
        return "Thiết kế đồ họa"
    return default


def load_domain_sources(repo_dir: Path) -> dict[DomainName, tuple[list[str], list[str]]]:
    sources_path = repo_dir / "data" / "sources.json"
    result: dict[DomainName, tuple[list[str], list[str]]] = {
        d: (list(DEFAULT_DOMAIN_SOURCES[d]["rss_feeds"]), list(DEFAULT_DOMAIN_SOURCES[d]["keywords"]))
        for d in DOMAINS
    }
    if not sources_path.exists():
        return result
    try:
        data = json.loads(sources_path.read_text(encoding="utf-8"))
        domains_obj = data.get("domains") if isinstance(data.get("domains"), dict) else None
        if domains_obj:
            for d in DOMAINS:
                cfg = domains_obj.get(d)
                if not isinstance(cfg, dict):
                    continue
                feeds = [u.strip() for u in cfg.get("rss_feeds", []) if isinstance(u, str) and normalize_url(u)]
                kws = [k.strip() for k in cfg.get("keywords", []) if isinstance(k, str) and k.strip()]
                if feeds or kws:
                    result[d] = (feeds or result[d][0], kws or result[d][1])
        elif isinstance(data.get("rss_feeds"), list):
            feeds = [u.strip() for u in data["rss_feeds"] if isinstance(u, str) and normalize_url(u)]
            kws = [k.strip() for k in data.get("keywords", []) if isinstance(k, str) and k.strip()]
            if feeds:
                result["IT & AI"] = (feeds, kws or result["IT & AI"][1])
    except (OSError, json.JSONDecodeError):
        pass
    return result


def load_existing_articles(articles_path: Path) -> list[Article]:
    if not articles_path.exists():
        return []
    try:
        raw = json.loads(articles_path.read_text(encoding="utf-8"))
        loaded: list[Article] = []
        for row in raw.get("articles", []):
            try:
                loaded.append(Article.model_validate(row))
            except ValidationError:
                continue
        return loaded
    except (OSError, json.JSONDecodeError):
        return []


def extract_json_array(text: str) -> list[dict[str, Any]]:
    match = re.search(r"\[.*\]", text, re.DOTALL)
    if not match:
        return []
    try:
        parsed = json.loads(match.group(0))
        return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        return []


def collect_gemini_search(client: genai.Client | None, domain: DomainName, keywords: list[str]) -> list[dict[str, str]]:
    if client is None:
        return []
    kw_text = ", ".join(keywords)
    prompt = (
        f"Tìm tối đa 4 tin tức mới nhất (ưu tiên 7 ngày qua) về thị trường việc làm, dự án, "
        f"hoặc công nghệ mới trong lĩnh vực '{domain}' xoay quanh từ khóa: {kw_text}. "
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


def _fetch_single_rss(feed_url: str, per_feed: int = 6) -> tuple[list[dict[str, str]], FailedSource | None]:
    headers = {"User-Agent": "Mozilla/5.0 (compatible; TechDesignPulseRadar/1.0)"}
    bucket: list[dict[str, str]] = []
    try:
        resp = requests.get(feed_url, headers=headers, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
        feed_title = clean_html(getattr(parsed.feed, "title", "") or urlparse(feed_url).netloc)
        for entry in parsed.entries[:per_feed]:
            url = normalize_url(getattr(entry, "link", ""))
            title = clean_html(getattr(entry, "title", ""))
            if not url or not title:
                continue
            summary = clean_html(getattr(entry, "summary", "") or getattr(entry, "description", ""))
            pub = getattr(entry, "published", None) or getattr(entry, "updated", None)
            bucket.append({
                "title": title,
                "url": url,
                "source_name": feed_title[:56],
                "published_at": to_iso_utc(pub),
                "raw_content": summary[:700],
            })
        return bucket, None
    except Exception as exc:
        return [], FailedSource(url=feed_url, error=str(exc)[:140])


def collect_all_domain_rss_parallel(
    domain_sources: dict[DomainName, tuple[list[str], list[str]]],
    executor: concurrent.futures.ThreadPoolExecutor,
    per_feed: int = 6,
) -> tuple[dict[DomainName, list[dict[str, str]]], list[FailedSource]]:
    """Fetch all RSS feeds across all 6 domains concurrently and record any failed feeds."""
    future_map: dict[DomainName, list[concurrent.futures.Future[tuple[list[dict[str, str]], FailedSource | None]]]] = {
        d: [executor.submit(_fetch_single_rss, url, per_feed) for url in domain_sources[d][0]]
        for d in DOMAINS
    }
    result: dict[DomainName, list[dict[str, str]]] = {}
    failures: list[FailedSource] = []
    for d in DOMAINS:
        buckets: list[list[dict[str, str]]] = []
        for fut in future_map[d]:
            bucket, err = fut.result()
            if err is not None:
                failures.append(err)
            elif bucket:
                buckets.append(bucket)
        interleaved: list[dict[str, str]] = []
        for idx in range(per_feed):
            for bucket in buckets:
                if idx < len(bucket):
                    interleaved.append(bucket[idx])
        result[d] = interleaved
    return result, failures


def _fetch_linkedin_jobs(browser_headers: dict[str, str]) -> dict[DomainName, list[dict[str, str]]]:
    by_domain: dict[DomainName, list[dict[str, str]]] = {d: [] for d in DOMAINS}
    linkedin_url = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
    for idx, (domain, query) in enumerate(LINKEDIN_DOMAIN_QUERIES.items()):
        if idx > 0:
            time.sleep(2.5)
        try:
            resp = requests.get(
                linkedin_url,
                params={"keywords": query, "location": "Vietnam"},
                headers=browser_headers,
                timeout=REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            for card in soup.select("li")[:4]:
                title_el = card.select_one("h3.base-search-card__title")
                company_el = card.select_one("h4.base-search-card__subtitle")
                loc_el = card.select_one("span.job-search-card__location")
                link_el = card.select_one("a.base-card__full-link")
                raw_href = link_el.get("href", "") if link_el else ""
                clean_link = normalize_url(str(raw_href).split("?")[0])
                title = clean_html(title_el.get_text(" ", strip=True) if title_el else "")
                if not title or not clean_link:
                    continue
                company = clean_html(company_el.get_text(" ", strip=True) if company_el else "Doanh nghiệp tại VN")
                location = clean_html(loc_el.get_text(" ", strip=True) if loc_el else "Vietnam")
                by_domain[domain].append({
                    "title": f"{title} tại {company}",
                    "url": clean_link,
                    "source_name": "LinkedIn Jobs",
                    "published_at": to_iso_utc(None),
                    "raw_content": f"Vị trí tuyển dụng: {title}. Công ty: {company}. Khu vực: {location}. Lĩnh vực: {domain}.",
                    "hint_category": "job_market",
                })
        except Exception:
            continue
    return by_domain


def _fetch_topdev_jobs(browser_headers: dict[str, str]) -> tuple[list[tuple[DomainName, dict[str, str]]], FailedSource | None]:
    items: list[tuple[DomainName, dict[str, str]]] = []
    try:
        resp = requests.get(TOPDEV_JOBS_API, headers=browser_headers, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        payload = resp.json()
        jobs = payload.get("data") if isinstance(payload, dict) else []
        if isinstance(jobs, list):
            for job in jobs[:15]:
                if not isinstance(job, dict):
                    continue
                title = clean_html(str(job.get("title") or ""))
                company_obj = job.get("company") if isinstance(job.get("company"), dict) else {}
                company = clean_html(str(company_obj.get("display_name") or job.get("company_name") or "Công ty IT VN"))
                salary_obj = job.get("salary") if isinstance(job.get("salary"), dict) else {}
                salary = clean_html(str(salary_obj.get("value") or job.get("salary_text") or "Thỏa thuận"))
                skills = job.get("skills_arr") or job.get("skills") or []
                skills_text = ", ".join(clean_html(str(s)) for s in skills[:5]) if isinstance(skills, list) else ""
                url = normalize_url(str(job.get("detail_url") or job.get("url") or ""))
                if not title or not url:
                    continue
                target_domain = infer_domain_from_text(f"{title} {skills_text}", default="IT & AI")
                items.append((target_domain, {
                    "title": f"{title} - {company}",
                    "url": url,
                    "source_name": "TopDev",
                    "published_at": to_iso_utc(str(job.get("published") or "")),
                    "raw_content": f"Vị trí: {title}. Công ty: {company}. Mức lương: {salary}. Kỹ năng: {skills_text}.",
                    "hint_category": "job_market",
                }))
        return items, None
    except Exception as exc:
        return [], FailedSource(url=TOPDEV_JOBS_API, error=str(exc)[:140])


def _fetch_itviec_gnews(browser_headers: dict[str, str]) -> tuple[list[tuple[DomainName, dict[str, str]]], FailedSource | None]:
    items: list[tuple[DomainName, dict[str, str]]] = []
    try:
        resp = requests.get(ITVIEC_GNEWS_RSS, headers=browser_headers, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
        for entry in parsed.entries[:8]:
            url = normalize_url(getattr(entry, "link", ""))
            title = clean_html(getattr(entry, "title", ""))
            if not url or not title:
                continue
            summary = clean_html(getattr(entry, "summary", "") or getattr(entry, "description", ""))
            pub = getattr(entry, "published", None) or getattr(entry, "updated", None)
            target_domain = infer_domain_from_text(f"{title} {summary}", default="IT & AI")
            items.append((target_domain, {
                "title": title,
                "url": url,
                "source_name": "ITviec / Google News",
                "published_at": to_iso_utc(pub),
                "raw_content": summary[:700] or title,
                "hint_category": "job_market",
            }))
        return items, None
    except Exception as exc:
        return [], FailedSource(url=ITVIEC_GNEWS_RSS, error=str(exc)[:140])


def _fetch_remoteok_jobs(browser_headers: dict[str, str]) -> tuple[list[tuple[DomainName, dict[str, str]]], FailedSource | None]:
    items: list[tuple[DomainName, dict[str, str]]] = []
    try:
        resp = requests.get(REMOTEOK_API, headers=browser_headers, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        rows = resp.json()
        if isinstance(rows, list) and len(rows) > 1:
            for job in rows[1:11]:
                if not isinstance(job, dict):
                    continue
                position = clean_html(str(job.get("position") or ""))
                company = clean_html(str(job.get("company") or "Remote Company"))
                location = clean_html(str(job.get("location") or "Remote"))
                tags = job.get("tags") if isinstance(job.get("tags"), list) else []
                tags_text = ", ".join(clean_html(str(t)) for t in tags[:6])
                s_min, s_max = job.get("salary_min"), job.get("salary_max")
                salary = f"${s_min}-${s_max}" if s_min and s_max else "Cạnh tranh"
                url = normalize_url(str(job.get("url") or job.get("apply_url") or ""))
                if not position or not url:
                    continue
                target_domain = infer_domain_from_text(f"{position} {tags_text}", default="IT & AI")
                items.append((target_domain, {
                    "title": f"[Remote] {position} at {company}",
                    "url": url,
                    "source_name": "RemoteOK",
                    "published_at": to_iso_utc(str(job.get("date") or "")),
                    "raw_content": f"Vị trí: {position}. Công ty: {company}. Khu vực: {location}. Đãi ngộ: {salary}. Kỹ năng: {tags_text}.",
                    "hint_category": "job_market",
                }))
        return items, None
    except Exception as exc:
        return [], FailedSource(url=REMOTEOK_API, error=str(exc)[:140])


def _fetch_hn_hiring(browser_headers: dict[str, str]) -> tuple[list[tuple[DomainName, dict[str, str]]], FailedSource | None]:
    items: list[tuple[DomainName, dict[str, str]]] = []
    try:
        resp = requests.get(HN_WHOS_HIRING_RSS, headers=browser_headers, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
        for entry in parsed.entries[:10]:
            url = normalize_url(getattr(entry, "link", ""))
            title = clean_html(getattr(entry, "title", ""))
            if not url or not title:
                continue
            summary = clean_html(getattr(entry, "summary", "") or getattr(entry, "description", ""))
            pub = getattr(entry, "published", None) or getattr(entry, "updated", None)
            target_domain = infer_domain_from_text(f"{title} {summary}", default="IT & AI")
            items.append((target_domain, {
                "title": title,
                "url": url,
                "source_name": "HN Who's Hiring",
                "published_at": to_iso_utc(pub),
                "raw_content": summary[:700] or title,
                "hint_category": "job_market",
            }))
        return items, None
    except Exception as exc:
        return [], FailedSource(url=HN_WHOS_HIRING_RSS, error=str(exc)[:140])


def fetch_job_market_signals(
    executor: concurrent.futures.ThreadPoolExecutor,
) -> tuple[dict[DomainName, list[dict[str, str]]], list[FailedSource]]:
    """Collect job postings & labor market signals concurrently across all job sources."""
    browser_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
    }

    f_linkedin = executor.submit(_fetch_linkedin_jobs, browser_headers)
    f_topdev = executor.submit(_fetch_topdev_jobs, browser_headers)
    f_itviec = executor.submit(_fetch_itviec_gnews, browser_headers)
    f_remoteok = executor.submit(_fetch_remoteok_jobs, browser_headers)
    f_hn = executor.submit(_fetch_hn_hiring, browser_headers)

    by_domain: dict[DomainName, list[dict[str, str]]] = f_linkedin.result()
    failures: list[FailedSource] = []
    for fut in (f_topdev, f_itviec, f_remoteok, f_hn):
        rows, err = fut.result()
        if err is not None:
            failures.append(err)
        for dom, item in rows:
            by_domain[dom].append(item)
    return by_domain, failures


def is_ollama_available() -> bool:
    try:
        resp = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=2)
        return resp.ok
    except requests.RequestException:
        return False


def build_batch_curation_prompt(
    items: list[dict[str, str]], domain: DomainName, keywords: list[str]
) -> str:
    entries_text = []
    for idx, item in enumerate(items):
        hint = (
            " | hint_category=job_market (BẮT BUỘC giữ category='job_market', tóm tắt rõ Vị trí/Xu hướng, Công ty/Khu vực, Kỹ năng chính, Mức đãi ngộ nếu có)"
            if item.get("hint_category") == "job_market"
            else ""
        )
        entries_text.append(
            f"[{idx}] Tiêu đề: {item['title']} | Nguồn: {item['source_name']}{hint}\n"
            f"    Nội dung: {item['raw_content'] or 'Không có mô tả thêm'}"
        )

    return (
        f"Bạn là biên tập viên chuyên ngành '{domain}' cho cổng tin tức Tech & Design Pulse Radar.\n"
        f"Từ khóa trọng tâm của ngành {domain}: {', '.join(keywords)}.\n"
        f"Hãy biên tập danh sách {len(items)} bài viết dưới đây sang tiếng Việt chuẩn xác thuật ngữ chuyên ngành:\n\n"
        + "\n".join(entries_text)
        + "\n\nYêu cầu trả về JSON object có trường `items` (mảng tương ứng từng bài):\n"
        "- index: Chỉ số nguyên [0..N-1] khớp đúng bài viết đầu vào.\n"
        "- title: Tiêu đề tiếng Việt súc tích, rõ trọng tâm.\n"
        "- summary: 2-3 câu tiếng Việt nêu rõ tác động kỹ thuật/nghề nghiệp (với job_market nêu rõ Vị trí, Công ty/Khu vực, Kỹ năng, Đãi ngộ).\n"
        "- category: Đúng 1 trong 3 giá trị: job_market, tech_innovation, industry_trend.\n"
        "- tags: Tối đa 4 thẻ ngắn gọn.\n"
        f"- relevance_score: Số nguyên 1-10 đánh giá mức độ liên quan với ngành {domain}."
    )


def curate_batch_with_ollama(
    items: list[dict[str, str]], domain: DomainName, keywords: list[str]
) -> list[CuratedBatchItemLLM]:
    payload = {
        "model": OLLAMA_MODEL,
        "messages": [{"role": "user", "content": build_batch_curation_prompt(items, domain, keywords)}],
        "stream": False,
        "think": False,
        "format": CuratedBatchLLM.model_json_schema(),
        "keep_alive": "5m",
        "options": {"num_ctx": 8192, "temperature": 0.1},
    }
    try:
        resp = requests.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload, timeout=90)
        resp.raise_for_status()
        content = resp.json().get("message", {}).get("content", "")
        batch = CuratedBatchLLM.model_validate_json(content)
        return batch.items
    except (requests.RequestException, ValidationError, ValueError):
        return []


def curate_batch_with_gemini(
    client: genai.Client, items: list[dict[str, str]], domain: DomainName, keywords: list[str]
) -> list[CuratedBatchItemLLM]:
    try:
        resp = client.models.generate_content(
            model=GEMINI_CURATION_MODEL,
            contents=build_batch_curation_prompt(items, domain, keywords),
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=CuratedBatchLLM,
                temperature=0.1,
            ),
        )
        if not resp.text:
            return []
        batch = CuratedBatchLLM.model_validate_json(resp.text)
        return batch.items
    except (ValidationError, Exception):
        return []


def interleave_candidates(job_items: list[dict[str, str]], news_items: list[dict[str, str]]) -> list[dict[str, str]]:
    """Interleave job market signals and technical news so both appear in every domain's candidate pool."""
    combined: list[dict[str, str]] = []
    max_len = max(len(job_items), len(news_items))
    for i in range(max_len):
        if i < len(job_items):
            combined.append(job_items[i])
        if i < len(news_items):
            combined.append(news_items[i])
    return combined


def select_balanced_articles(by_domain_curated: dict[DomainName, list[Article]]) -> list[Article]:
    """Select top 5 per domain while guaranteeing >= 6-10 job_market articles overall."""
    selected_by_domain: dict[DomainName, list[Article]] = {}
    reserve_jobs: list[Article] = []

    for d in DOMAINS:
        items = sorted(by_domain_curated.get(d, []), key=lambda a: (a.relevance_score, a.published_at), reverse=True)
        chosen = items[:TOP_PER_DOMAIN]
        selected_by_domain[d] = chosen
        chosen_ids = {a.id for a in chosen}
        for extra in items[TOP_PER_DOMAIN:]:
            if extra.category == "job_market" and extra.id not in chosen_ids:
                reserve_jobs.append(extra)

    def current_job_count() -> int:
        return sum(1 for lst in selected_by_domain.values() for a in lst if a.category == "job_market")

    reserve_jobs.sort(key=lambda a: (a.relevance_score, a.published_at), reverse=True)
    for job_art in reserve_jobs:
        if current_job_count() >= MIN_JOB_MARKET_ARTICLES:
            break
        dom_list = selected_by_domain[job_art.domain]
        non_job_indices = [i for i, a in enumerate(dom_list) if a.category != "job_market"]
        if non_job_indices:
            replace_idx = min(non_job_indices, key=lambda idx: dom_list[idx].relevance_score)
            dom_list[replace_idx] = job_art
        elif len(dom_list) < TOP_PER_DOMAIN + 1:
            dom_list.append(job_art)

    final_articles = [art for lst in selected_by_domain.values() for art in lst]
    final_articles.sort(key=lambda a: (a.relevance_score, a.published_at), reverse=True)
    return final_articles


def build_market_pulse_note(articles: list[Article]) -> str:
    if not articles:
        return "Chưa ghi nhận tín hiệu nổi bật mới trong phiên thu thập hôm nay."
    active_domains = [d for d in DOMAINS if any(a.domain == d for a in articles)]
    job_count = sum(1 for a in articles if a.category == "job_market")
    top_tags: list[str] = []
    for art in articles[:10]:
        for tag in art.tags:
            if tag not in top_tags:
                top_tags.append(tag)
            if len(top_tags) >= 5:
                break
        if len(top_tags) >= 5:
            break
    focus = ", ".join(top_tags) if top_tags else "Công nghệ & Thiết kế"
    return (
        f"Tổng hợp {len(articles)} tín hiệu mới ({job_count} tin thị trường việc làm) trên {len(active_domains)} lĩnh vực "
        f"xoay quanh {focus}; tiêu điểm là \"{articles[0].title}\"."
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
    rel_files = ["data/articles.json", "data/metrics.json"]
    subprocess.run(["git", "add", *rel_files], cwd=repo_dir, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    diff = subprocess.run(["git", "diff", "--cached", "--quiet", "--", *rel_files], cwd=repo_dir)
    if diff.returncode == 0:
        return
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    subprocess.run(
        ["git", "commit", "-m", f"chore(data): update multi-domain pulse news ({stamp})"],
        cwd=repo_dir,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    subprocess.run(["git", "push"], cwd=repo_dir, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def main() -> int:
    start_ts = time.monotonic()
    parser = argparse.ArgumentParser(description="Tech & Design Pulse Radar ETL Pipeline")
    parser.add_argument("--publish", action="store_true", help="Git add, commit and push updated articles.json and metrics.json")
    args = parser.parse_args()

    repo_dir = Path(os.environ.get("WEB_REPO_DIR") or Path(__file__).resolve().parent.parent).resolve()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    gemini_client = genai.Client(api_key=api_key) if api_key else None

    use_ollama = is_ollama_available()
    if not use_ollama and gemini_client is None:
        print("Error: Neither local Ollama (127.0.0.1:11434) nor GEMINI_API_KEY is available.", file=sys.stderr)
        return 1

    engine_type: Literal["ollama", "gemini"] = "ollama" if use_ollama else "gemini"
    engine_model = f"ollama/{OLLAMA_MODEL}" if use_ollama else f"gemini/{GEMINI_CURATION_MODEL}"

    domain_sources = load_domain_sources(repo_dir)
    articles_path = repo_dir / "data" / "articles.json"
    metrics_path = repo_dir / "data" / "metrics.json"
    existing_articles = load_existing_articles(articles_path)

    seen_urls: set[str] = {normalize_url(a.url) for a in existing_articles if normalize_url(a.url)}
    seen_titles: list[str] = [normalize_title(a.title) for a in existing_articles if normalize_title(a.title)]

    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        rss_by_domain, rss_failures = collect_all_domain_rss_parallel(domain_sources, executor, per_feed=6)
        job_signals_by_domain, job_failures = fetch_job_market_signals(executor)
        search_futures = {
            d: executor.submit(collect_gemini_search, gemini_client, d, domain_sources[d][1])
            for d in DOMAINS
        }
        search_by_domain = {d: fut.result() for d, fut in search_futures.items()}

    failed_sources = rss_failures + job_failures
    raw_collected = 0
    duplicates_removed = 0
    by_domain_curated: dict[DomainName, list[Article]] = {d: [] for d in DOMAINS}
    for art in existing_articles:
        by_domain_curated[art.domain].append(art)

    newly_curated_count = 0

    for domain in DOMAINS:
        _, keywords = domain_sources[domain]
        news_items = search_by_domain.get(domain, []) + rss_by_domain.get(domain, [])
        job_items = job_signals_by_domain.get(domain, [])
        raw_candidates = interleave_candidates(job_items, news_items)
        raw_collected += len(raw_candidates)

        deduped_domain: list[dict[str, str]] = []
        for item in raw_candidates:
            url = normalize_url(item.get("url", ""))
            norm_title = normalize_title(item.get("title", ""))
            if not url or url in seen_urls or is_duplicate_title(norm_title, seen_titles):
                duplicates_removed += 1
                continue
            seen_urls.add(url)
            seen_titles.append(norm_title)
            item["url"] = url
            deduped_domain.append(item)
            if len(deduped_domain) >= MAX_CANDIDATES_PER_DOMAIN:
                break

        if not deduped_domain:
            continue

        curated_batch = (
            curate_batch_with_ollama(deduped_domain, domain, keywords)
            if use_ollama
            else curate_batch_with_gemini(gemini_client, deduped_domain, domain, keywords)  # type: ignore[arg-type]
        )

        seen_indices: set[int] = set()
        for curated in curated_batch:
            if curated.index in seen_indices or not (0 <= curated.index < len(deduped_domain)):
                continue
            seen_indices.add(curated.index)
            if curated.relevance_score < 6:
                continue
            src_item = deduped_domain[curated.index]
            category = "job_market" if src_item.get("hint_category") == "job_market" else curated.category
            tags = [t.strip() for t in curated.tags if t.strip()][:4] or [domain]
            by_domain_curated[domain].append(
                Article(
                    id=article_id_from_url(src_item["url"]),
                    domain=domain,
                    title=curated.title,
                    summary=curated.summary,
                    category=category,
                    tags=tags,
                    relevance_score=curated.relevance_score,
                    source_name=src_item["source_name"],
                    url=src_item["url"],
                    published_at=src_item["published_at"],
                )
            )
            newly_curated_count += 1

    final_articles = select_balanced_articles(by_domain_curated)
    if not final_articles:
        print("Error: No curated articles available across all 6 domains.", file=sys.stderr)
        return 1

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    feed = NewsFeed(
        updated_at=now_iso,
        total_articles=len(final_articles),
        market_pulse_note=build_market_pulse_note(final_articles),
        articles=final_articles,
    )
    atomic_write_json(articles_path, feed.model_dump())

    metrics = ETLMetrics(
        last_run=now_iso,
        engine=engine_type,
        model=engine_model,
        raw_collected=raw_collected,
        duplicates_removed=duplicates_removed,
        saved_articles=len(final_articles),
        execution_seconds=round(time.monotonic() - start_ts, 2),
        failed_sources=failed_sources,
    )
    atomic_write_json(metrics_path, metrics.model_dump())

    if args.publish:
        publish_changes(repo_dir)

    domain_counts = {d: sum(1 for a in final_articles if a.domain == d) for d in DOMAINS}
    job_total = sum(1 for a in final_articles if a.category == "job_market")
    breakdown = ", ".join(f"{d}:{domain_counts.get(d, 0)}" for d in DOMAINS)
    top_titles = " | ".join(a.title for a in final_articles[:3])
    print(f"Status: OK (new:{newly_curated_count}, deduped:{duplicates_removed}, failed_rss:{len(failed_sources)})")
    print(f"Engine: {engine_model} ({metrics.execution_seconds}s)")
    print(f"Saved: {len(final_articles)} articles (jobs:{job_total} | {breakdown})")
    print(f"Top 3: {top_titles}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ETL failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
