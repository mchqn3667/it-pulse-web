export const prerender = false;

import type { APIRoute } from 'astro';
import { getEnv, getGitHubConfig, githubHeaders, jsonResponse, verifyPin } from '../../lib/server-utils';

export const ALLOWED_DOMAINS = [
  'IT & AI',
  'Vi mạch',
  'Điện',
  'Cơ khí',
  'Hàng không',
  'Thiết kế đồ họa',
] as const;

export type DomainName = (typeof ALLOWED_DOMAINS)[number];

export interface DomainSourceConfig {
  rss_feeds: string[];
  keywords: string[];
}

export type DomainsMap = Record<DomainName, DomainSourceConfig>;

function createEmptyDomainsMap(): DomainsMap {
  return {
    'IT & AI': { rss_feeds: [], keywords: [] },
    'Vi mạch': { rss_feeds: [], keywords: [] },
    'Điện': { rss_feeds: [], keywords: [] },
    'Cơ khí': { rss_feeds: [], keywords: [] },
    'Hàng không': { rss_feeds: [], keywords: [] },
    'Thiết kế đồ họa': { rss_feeds: [], keywords: [] },
  };
}

function isValidHttpUrl(raw: string): boolean {
  try {
    const parsed = new URL(raw);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

function normalizeDomainsPayload(raw: unknown): DomainsMap {
  const result = createEmptyDomainsMap();
  if (!raw || typeof raw !== 'object') return result;

  const obj = raw as {
    domains?: Record<string, { rss_feeds?: unknown; keywords?: unknown }>;
    rss_feeds?: unknown;
    keywords?: unknown;
  };

  if (obj.domains && typeof obj.domains === 'object') {
    for (const domain of ALLOWED_DOMAINS) {
      const entry = obj.domains[domain];
      if (!entry || typeof entry !== 'object') continue;
      result[domain] = {
        rss_feeds: Array.isArray(entry.rss_feeds)
          ? entry.rss_feeds.filter((x): x is string => typeof x === 'string')
          : [],
        keywords: Array.isArray(entry.keywords)
          ? entry.keywords.filter((x): x is string => typeof x === 'string')
          : [],
      };
    }
    return result;
  }

  // Fallback for legacy flat format
  if (Array.isArray(obj.rss_feeds) || Array.isArray(obj.keywords)) {
    result['IT & AI'] = {
      rss_feeds: Array.isArray(obj.rss_feeds)
        ? obj.rss_feeds.filter((x): x is string => typeof x === 'string')
        : [],
      keywords: Array.isArray(obj.keywords)
        ? obj.keywords.filter((x): x is string => typeof x === 'string')
        : [],
    };
  }
  return result;
}

async function fetchSourcesFromGitHub(owner: string, repo: string, pat: string) {
  const url = `https://api.github.com/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/contents/data/sources.json?ref=main`;
  const res = await fetch(url, { headers: githubHeaders(pat) });
  if (!res.ok) {
    const detail = await res.text();
    throw new Error(`GitHub Contents API lỗi (${res.status}): ${detail}`);
  }
  const fileData = (await res.json()) as { content: string; sha: string };
  const decoded = Buffer.from(fileData.content.replace(/\n/g, ''), 'base64').toString('utf8');
  const parsed = JSON.parse(decoded);
  return {
    sha: fileData.sha,
    domains: normalizeDomainsPayload(parsed),
  };
}

export const GET: APIRoute = async () => {
  const gh = getGitHubConfig();
  if (!gh.ok) {
    return jsonResponse(
      { error: 'Thiếu cấu hình GitHub trên máy chủ.' },
      500,
      { 'Cache-Control': 'no-store' },
    );
  }

  try {
    const data = await fetchSourcesFromGitHub(gh.owner, gh.repo, gh.pat);
    return jsonResponse(
      { domains: data.domains },
      200,
      { 'Cache-Control': 'no-store' },
    );
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : String(err);
    return jsonResponse({ error: message }, 502, { 'Cache-Control': 'no-store' });
  }
};

export const POST: APIRoute = async ({ request }) => {
  const expectedPin = getEnv('REFRESH_PIN');
  if (!expectedPin) {
    return jsonResponse({ error: 'Chưa cấu hình REFRESH_PIN trên máy chủ.' }, 500);
  }

  let body: { pin?: string; domains?: unknown };
  try {
    body = await request.json();
  } catch {
    return jsonResponse({ error: 'Dữ liệu JSON không hợp lệ.' }, 400);
  }

  const inputPin = typeof body.pin === 'string' ? body.pin.trim() : '';
  if (!verifyPin(inputPin, expectedPin)) {
    return jsonResponse({ error: 'Mã PIN không chính xác.' }, 401);
  }

  if (!body.domains || typeof body.domains !== 'object') {
    return jsonResponse({ error: 'Thiếu dữ liệu cấu hình domains hợp lệ.' }, 400);
  }

  const rawDomains = body.domains as Record<string, { rss_feeds?: unknown; keywords?: unknown }>;
  const cleanedDomains = createEmptyDomainsMap();
  let totalFeeds = 0;

  for (const domain of ALLOWED_DOMAINS) {
    const entry = rawDomains[domain];
    if (!entry || typeof entry !== 'object') continue;

    const feeds: string[] = [];
    const seenFeeds = new Set<string>();
    if (Array.isArray(entry.rss_feeds)) {
      for (const item of entry.rss_feeds) {
        if (typeof item !== 'string') continue;
        const trimmed = item.trim();
        if (!trimmed) continue;
        if (!isValidHttpUrl(trimmed)) {
          return jsonResponse({ error: `URL RSS không hợp lệ (${domain}): ${trimmed}` }, 400);
        }
        if (!seenFeeds.has(trimmed)) {
          seenFeeds.add(trimmed);
          feeds.push(trimmed);
        }
      }
    }

    const keywords: string[] = [];
    const seenKeywords = new Set<string>();
    if (Array.isArray(entry.keywords)) {
      for (const item of entry.keywords) {
        if (typeof item !== 'string') continue;
        const trimmed = item.trim();
        if (trimmed && !seenKeywords.has(trimmed.toLowerCase())) {
          seenKeywords.add(trimmed.toLowerCase());
          keywords.push(trimmed);
        }
      }
    }

    cleanedDomains[domain] = { rss_feeds: feeds, keywords };
    totalFeeds += feeds.length;
  }

  if (totalFeeds === 0) {
    return jsonResponse({ error: 'Cần ít nhất 1 nguồn RSS hợp lệ.' }, 400);
  }

  const gh = getGitHubConfig();
  if (!gh.ok) return gh.response;

  try {
    const current = await fetchSourcesFromGitHub(gh.owner, gh.repo, gh.pat);
    const updatedJson = JSON.stringify({ domains: cleanedDomains }, null, 2) + '\n';

    const putUrl = `https://api.github.com/repos/${encodeURIComponent(gh.owner)}/${encodeURIComponent(gh.repo)}/contents/data/sources.json`;
    const putRes = await fetch(putUrl, {
      method: 'PUT',
      headers: {
        ...githubHeaders(gh.pat),
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        message: 'chore(config): update multi-domain RSS sources and keywords [skip ci]',
        content: Buffer.from(updatedJson, 'utf8').toString('base64'),
        sha: current.sha,
        branch: 'main',
      }),
    });

    if (!putRes.ok) {
      const detail = await putRes.text();
      return jsonResponse({ error: `Không thể cập nhật GitHub (${putRes.status}): ${detail}` }, putRes.status);
    }

    return jsonResponse({ ok: true, domains: cleanedDomains }, 200);
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : String(err);
    return jsonResponse({ error: message }, 502);
  }
};
