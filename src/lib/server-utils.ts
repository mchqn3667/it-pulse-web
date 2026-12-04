import { createHash, timingSafeEqual } from 'node:crypto';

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
