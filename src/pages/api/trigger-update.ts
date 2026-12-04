export const prerender = false;

import type { APIRoute } from 'astro';
import { getEnv, getGitHubConfig, githubHeaders, jsonResponse, verifyPin } from '../../lib/server-utils';

export const POST: APIRoute = async ({ request }) => {
  const expectedPin = getEnv('REFRESH_PIN');
  if (!expectedPin) {
    return jsonResponse({ error: 'Chưa cấu hình REFRESH_PIN trên máy chủ.' }, 500);
  }

  let body: { pin?: string };
  try {
    body = await request.json();
  } catch {
    return jsonResponse({ error: 'Dữ liệu JSON không hợp lệ.' }, 400);
  }

  const inputPin = typeof body.pin === 'string' ? body.pin.trim() : '';
  if (!verifyPin(inputPin, expectedPin)) {
    return jsonResponse({ error: 'Mã PIN không chính xác.' }, 401);
  }

  const gh = getGitHubConfig();
  if (!gh.ok) return gh.response;

  const url = `https://api.github.com/repos/${encodeURIComponent(gh.owner)}/${encodeURIComponent(gh.repo)}/actions/workflows/daily-it-news.yml/dispatches`;
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      ...githubHeaders(gh.pat),
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ ref: 'main' }),
  });

  if (!res.ok) {
    const detail = await res.text();
    return jsonResponse(
      { error: `Không thể kích hoạt GitHub Actions (${res.status}): ${detail}` },
      res.status,
    );
  }

  return jsonResponse({ ok: true, triggered_at: new Date().toISOString() }, 200);
};
