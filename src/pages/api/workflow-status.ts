export const prerender = false;

import type { APIRoute } from 'astro';
import { getGitHubConfig, githubHeaders, jsonResponse } from '../../lib/server-utils';

export const GET: APIRoute = async () => {
  const gh = getGitHubConfig();
  if (!gh.ok) {
    return jsonResponse(
      { error: 'Thiếu cấu hình GitHub trên máy chủ.' },
      500,
      { 'Cache-Control': 'no-store' },
    );
  }

  const url = `https://api.github.com/repos/${encodeURIComponent(gh.owner)}/${encodeURIComponent(gh.repo)}/actions/workflows/daily-it-news.yml/runs?per_page=1`;
  const res = await fetch(url, {
    headers: githubHeaders(gh.pat),
  });

  if (!res.ok) {
    const detail = await res.text();
    return jsonResponse(
      { error: `Lỗi truy vấn GitHub Actions (${res.status}): ${detail}` },
      res.status,
      { 'Cache-Control': 'no-store' },
    );
  }

  const data = (await res.json()) as {
    workflow_runs?: Array<{
      id: number;
      status: string;
      conclusion: string | null;
      created_at: string;
      html_url: string;
    }>;
  };

  const latest = data.workflow_runs?.[0];
  if (!latest) {
    return jsonResponse(
      { id: null, status: null, conclusion: null, created_at: null, html_url: null },
      200,
      { 'Cache-Control': 'no-store' },
    );
  }

  return jsonResponse(
    {
      id: latest.id,
      status: latest.status,
      conclusion: latest.conclusion,
      created_at: latest.created_at,
      html_url: latest.html_url,
    },
    200,
    { 'Cache-Control': 'no-store' },
  );
};
