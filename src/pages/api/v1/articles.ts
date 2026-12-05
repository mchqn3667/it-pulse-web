export const prerender = false;

import type { APIRoute } from 'astro';
import articlesData from '../../../../data/articles.json';
import { checkRateLimit, getClientIp, jsonResponse } from '../../../lib/server-utils';

const VALID_CATEGORIES = new Set(['job_market', 'tech_innovation', 'industry_trend']);

export const GET: APIRoute = async ({ request, url, clientAddress }) => {
  const ip = getClientIp(request, clientAddress);
  const limitCheck = checkRateLimit('v1_articles', ip, 60, 60_000);
  if (!limitCheck.allowed) {
    return jsonResponse(
      { error: 'Quá nhiều yêu cầu. Vui lòng thử lại sau ít giây.' },
      429,
      { 'Retry-After': String(limitCheck.retryAfterSec), 'Cache-Control': 'no-store' },
    );
  }

  const category = url.searchParams.get('category')?.trim() || '';
  const domain = url.searchParams.get('domain')?.trim() || '';
  const minScoreParam = url.searchParams.get('min_score');
  const limitParam = url.searchParams.get('limit');
  const offsetParam = url.searchParams.get('offset');

  if (category && !VALID_CATEGORIES.has(category)) {
    return jsonResponse(
      { error: 'Tham số category không hợp lệ (job_market | tech_innovation | industry_trend).' },
      400,
    );
  }

  const minScore = minScoreParam !== null ? Number.parseInt(minScoreParam, 10) : 1;
  if (Number.isNaN(minScore) || minScore < 1 || minScore > 10) {
    return jsonResponse({ error: 'Tham số min_score phải là số nguyên từ 1 đến 10.' }, 400);
  }

  const parsedLimit = limitParam !== null ? Number.parseInt(limitParam, 10) : 20;
  const limit = Number.isNaN(parsedLimit) ? 20 : Math.min(50, Math.max(1, parsedLimit));

  const parsedOffset = offsetParam !== null ? Number.parseInt(offsetParam, 10) : 0;
  const offset = Number.isNaN(parsedOffset) ? 0 : Math.max(0, parsedOffset);

  const allArticles = Array.isArray(articlesData.articles) ? articlesData.articles : [];
  const filtered = allArticles.filter((item) => {
    if (category && item.category !== category) return false;
    if (domain && (item as { domain?: string }).domain !== domain) return false;
    if (typeof item.relevance_score === 'number' && item.relevance_score < minScore) return false;
    return true;
  });

  const paged = filtered.slice(offset, offset + limit);

  return jsonResponse(
    {
      meta: {
        total: filtered.length,
        limit,
        offset,
        updated_at: articlesData.updated_at || null,
      },
      data: paged,
    },
    200,
    {
      'Cache-Control': 'public, s-maxage=3600, stale-while-revalidate=86400',
    },
  );
};
