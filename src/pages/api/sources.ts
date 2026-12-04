export const prerender = false;

import type { APIRoute } from 'astro';
import { getEnv, getGitHubConfig, githubHeaders, jsonResponse, verifyPin } from '../../lib/server-utils';

interface SourcesPayload {
  rss_feeds: string[];
  keywords: string[];
}

function isValidHttpUrl(raw: string): boolean {
  try {
    const parsed = new URL(raw);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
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
  const parsed = JSON.parse(decoded) as Partial<SourcesPayload>;
  return {
    sha: fileData.sha,
    rss_feeds: Array.isArray(parsed.rss_feeds) ? parsed.rss_feeds : [],
    keywords: Array.isArray(parsed.keywords) ? parsed.keywords : [],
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
      { rss_feeds: data.rss_feeds, keywords: data.keywords },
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

  let body: { pin?: string; rss_feeds?: unknown; keywords?: unknown };
  try {
    body = await request.json();
  } catch {
    return jsonResponse({ error: 'Dữ liệu JSON không hợp lệ.' }, 400);
  }

  const inputPin = typeof body.pin === 'string' ? body.pin.trim() : '';
  if (!verifyPin(inputPin, expectedPin)) {
    return jsonResponse({ error: 'Mã PIN không chính xác.' }, 401);
  }

  if (!Array.isArray(body.rss_feeds) || !Array.isArray(body.keywords)) {
    return jsonResponse({ error: 'Danh sách rss_feeds và keywords phải là mảng.' }, 400);
  }

  const cleanedFeeds: string[] = [];
  const seenFeeds = new Set<string>();
  for (const item of body.rss_feeds) {
    if (typeof item !== 'string') continue;
    const trimmed = item.trim();
    if (!trimmed) continue;
    if (!isValidHttpUrl(trimmed)) {
      return jsonResponse({ error: `URL RSS không hợp lệ: ${trimmed}` }, 400);
    }
    if (!seenFeeds.has(trimmed)) {
      seenFeeds.add(trimmed);
      cleanedFeeds.push(trimmed);
    }
  }

  const cleanedKeywords: string[] = [];
  const seenKeywords = new Set<string>();
  for (const item of body.keywords) {
    if (typeof item !== 'string') continue;
    const trimmed = item.trim();
    if (trimmed && !seenKeywords.has(trimmed.toLowerCase())) {
      seenKeywords.add(trimmed.toLowerCase());
      cleanedKeywords.push(trimmed);
    }
  }

  if (cleanedFeeds.length === 0 || cleanedKeywords.length === 0) {
    return jsonResponse({ error: 'Cần ít nhất 1 nguồn RSS và 1 từ khóa hợp lệ.' }, 400);
  }

  const gh = getGitHubConfig();
  if (!gh.ok) return gh.response;

  try {
    const current = await fetchSourcesFromGitHub(gh.owner, gh.repo, gh.pat);
    const updatedJson = JSON.stringify(
      { rss_feeds: cleanedFeeds, keywords: cleanedKeywords },
      null,
      2,
    ) + '\n';

    const putUrl = `https://api.github.com/repos/${encodeURIComponent(gh.owner)}/${encodeURIComponent(gh.repo)}/contents/data/sources.json`;
    const putRes = await fetch(putUrl, {
      method: 'PUT',
      headers: {
        ...githubHeaders(gh.pat),
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        message: 'chore(config): update RSS sources and keywords [skip ci]',
        content: Buffer.from(updatedJson, 'utf8').toString('base64'),
        sha: current.sha,
        branch: 'main',
      }),
    });

    if (!putRes.ok) {
      const detail = await putRes.text();
      return jsonResponse({ error: `Không thể cập nhật GitHub (${putRes.status}): ${detail}` }, putRes.status);
    }

    return jsonResponse({ ok: true, rss_feeds: cleanedFeeds, keywords: cleanedKeywords }, 200);
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : String(err);
    return jsonResponse({ error: message }, 502);
  }
};
