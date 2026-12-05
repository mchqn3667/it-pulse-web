import { createHash, timingSafeEqual } from 'node:crypto';

export interface WorkflowRunInfo {
  id: number;
  status: string;
  conclusion: string | null;
  created_at: string;
  updated_at?: string;
  html_url: string;
}

const rateLimitStore = new Map<string, { count: number; resetAt: number }>();

export function getEnv(name: string): string {
  const metaVal = (import.meta.env as Record<string, string | undefined>)[name];
  const procVal = typeof process !== 'undefined' ? process.env[name] : undefined;
  return (metaVal || procVal || '').trim();
}

export function jsonResponse(
  data: unknown,
  status = 200,
  extraHeaders: Record<string, string> = {},
): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      ...extraHeaders,
    },
  });
}

export function getClientIp(request: Request, clientAddress?: string): string {
  const fwd = request.headers.get('x-forwarded-for');
  if (fwd) {
    const first = fwd.split(',')[0]?.trim();
    if (first) return first;
  }
  const realIp = request.headers.get('x-real-ip')?.trim();
  if (realIp) return realIp;
  return clientAddress || 'unknown';
}

export function checkRateLimit(
  bucket: string,
  ip: string,
  maxRequests: number,
  windowMs: number,
): { allowed: boolean; retryAfterSec: number } {
  const now = Date.now();
  if (rateLimitStore.size > 500) {
    for (const [k, v] of rateLimitStore.entries()) {
      if (v.resetAt <= now) rateLimitStore.delete(k);
    }
  }
  const key = `${bucket}:${ip}`;
  const entry = rateLimitStore.get(key);
  if (!entry || entry.resetAt <= now) {
    rateLimitStore.set(key, { count: 1, resetAt: now + windowMs });
    return { allowed: true, retryAfterSec: 0 };
  }
  if (entry.count >= maxRequests) {
    return { allowed: false, retryAfterSec: Math.max(1, Math.ceil((entry.resetAt - now) / 1000)) };
  }
  entry.count += 1;
  return { allowed: true, retryAfterSec: 0 };
}

export function handleGeminiError(err: unknown): Response {
  const status =
    typeof (err as { status?: number })?.status === 'number'
      ? (err as { status: number }).status
      : 0;
  const message = err instanceof Error ? err.message : String(err);

  if (
    status === 429 ||
    message.includes('429') ||
    message.includes('RESOURCE_EXHAUSTED') ||
    message.toLowerCase().includes('quota')
  ) {
    return jsonResponse(
      {
        error:
          'Hệ thống AI đang quá tải hoặc tạm hết hạn mức (HTTP 429). Vui lòng thử lại sau ít phút.',
      },
      429,
    );
  }
  return jsonResponse({ error: `Lỗi phân tích AI: ${message}` }, 500);
}

export function verifyPin(inputPin: string, expectedPin: string): boolean {
  if (!inputPin || !expectedPin) return false;
  const a = createHash('sha256').update(inputPin, 'utf8').digest();
  const b = createHash('sha256').update(expectedPin, 'utf8').digest();
  return timingSafeEqual(a, b);
}

export function getGitHubConfig():
  | { ok: true; pat: string; owner: string; repo: string }
  | { ok: false; response: Response } {
  const pat = getEnv('GITHUB_PAT');
  const owner = getEnv('GITHUB_OWNER');
  const repo = getEnv('GITHUB_REPO');
  if (!pat || !owner || !repo) {
    return {
      ok: false,
      response: jsonResponse(
        { error: 'Thiếu cấu hình biến môi trường GitHub (GITHUB_PAT, GITHUB_OWNER, GITHUB_REPO).' },
        500,
      ),
    };
  }
  return { ok: true, pat, owner, repo };
}

export function githubHeaders(pat: string): Record<string, string> {
  return {
    Authorization: `Bearer ${pat}`,
    Accept: 'application/vnd.github+json',
    'X-GitHub-Api-Version': '2022-11-28',
    'User-Agent': 'it-pulse-radar',
  };
}

export async function fetchLatestWorkflowRun(
  owner: string,
  repo: string,
  pat: string,
): Promise<{ ok: true; run: WorkflowRunInfo | null } | { ok: false; status: number; detail: string }> {
  const url = `https://api.github.com/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/actions/workflows/daily-it-news.yml/runs?per_page=1`;
  const res = await fetch(url, { headers: githubHeaders(pat) });
  if (!res.ok) {
    return { ok: false, status: res.status, detail: await res.text() };
  }
  const data = (await res.json()) as { workflow_runs?: WorkflowRunInfo[] };
  return { ok: true, run: data.workflow_runs?.[0] ?? null };
}
