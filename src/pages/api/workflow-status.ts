export const prerender = false;

import type { APIRoute } from 'astro';
import {
  fetchLatestWorkflowRun,
  getGitHubConfig,
  jsonResponse,
} from '../../lib/server-utils';

export const GET: APIRoute = async () => {
  const gh = getGitHubConfig();
  if (!gh.ok) {
    return jsonResponse(
      { error: 'Thiếu cấu hình GitHub trên máy chủ.' },
      500,
      { 'Cache-Control': 'no-store' },
    );
  }

  const latestCheck = await fetchLatestWorkflowRun(gh.owner, gh.repo, gh.pat);
  if (!latestCheck.ok) {
    return jsonResponse(
      { error: `Lỗi truy vấn GitHub Actions (${latestCheck.status}): ${latestCheck.detail}` },
      latestCheck.status,
      { 'Cache-Control': 'no-store' },
    );
  }

  const latest = latestCheck.run;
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
