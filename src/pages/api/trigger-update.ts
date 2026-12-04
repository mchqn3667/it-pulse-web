export const prerender = false;

import type { APIRoute } from 'astro';
import {
  fetchLatestWorkflowRun,
  getGitHubConfig,
  githubHeaders,
  jsonResponse,
} from '../../lib/server-utils';

const COOLDOWN_MS = 15 * 60 * 1000;

export const POST: APIRoute = async () => {
  const gh = getGitHubConfig();
  if (!gh.ok) return gh.response;

  const latestCheck = await fetchLatestWorkflowRun(gh.owner, gh.repo, gh.pat);
  if (!latestCheck.ok) {
    return jsonResponse(
      { error: `Lỗi kiểm tra trạng thái GitHub Actions (${latestCheck.status}): ${latestCheck.detail}` },
      latestCheck.status,
    );
  }

  const latest = latestCheck.run;
  if (latest && (latest.status === 'queued' || latest.status === 'in_progress')) {
    return jsonResponse(
      {
        ok: true,
        already_running: true,
        run_id: latest.id,
        status: latest.status,
        created_at: latest.created_at,
        html_url: latest.html_url,
      },
      200,
    );
  }

  if (latest && latest.status === 'completed' && latest.conclusion === 'success') {
    const referenceIso = latest.updated_at || latest.created_at;
    const referenceMs = Date.parse(referenceIso);
    if (!Number.isNaN(referenceMs) && Date.now() - referenceMs < COOLDOWN_MS) {
      return jsonResponse(
        {
          ok: true,
          cooldown: true,
          message: 'Dữ liệu vừa được cập nhật cách đây ít phút (đã là bản mới nhất).',
          last_updated_at: referenceIso,
          html_url: latest.html_url,
        },
        200,
      );
    }
  }

  const dispatchUrl = `https://api.github.com/repos/${encodeURIComponent(gh.owner)}/${encodeURIComponent(gh.repo)}/actions/workflows/daily-it-news.yml/dispatches`;
  const res = await fetch(dispatchUrl, {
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

  return jsonResponse({ ok: true, cooldown: false, triggered_at: new Date().toISOString() }, 200);
};
