export const prerender = false;

import type { APIRoute } from 'astro';
import { GoogleGenAI, Type } from '@google/genai';
import {
  checkRateLimit,
  getClientIp,
  getEnv,
  handleGeminiError,
  jsonResponse,
} from '../../lib/server-utils';

const MAX_SKILLS_CHARS = 1500;

export const POST: APIRoute = async ({ request, clientAddress }) => {
  const ip = getClientIp(request, clientAddress);
  const rate = checkRateLimit('skill_match', ip, 12, 60_000);
  if (!rate.allowed) {
    return jsonResponse(
      { error: 'Bạn đang gửi yêu cầu so khớp quá nhanh. Vui lòng chờ vài giây rồi thử lại.' },
      429,
      { 'Retry-After': String(rate.retryAfterSec) },
    );
  }

  const apiKey = getEnv('GEMINI_API_KEY');
  if (!apiKey) {
    return jsonResponse({ error: 'Chưa cấu hình GEMINI_API_KEY trên máy chủ.' }, 500);
  }

  let body: {
    title?: string;
    summary?: string;
    domain?: string;
    tags?: string[];
    user_skills?: string;
  };
  try {
    body = await request.json();
  } catch {
    return jsonResponse({ error: 'Dữ liệu JSON gửi lên không hợp lệ.' }, 400);
  }

  const title = typeof body.title === 'string' ? body.title.trim().slice(0, 300) : '';
  const summary = typeof body.summary === 'string' ? body.summary.trim().slice(0, 1500) : '';
  const domain = typeof body.domain === 'string' && body.domain.trim()
    ? body.domain.trim().slice(0, 60)
    : 'IT & AI';
  const tags = Array.isArray(body.tags)
    ? body.tags.filter((t): t is string => typeof t === 'string').slice(0, 6)
    : [];
  const rawSkills = typeof body.user_skills === 'string' ? body.user_skills.trim() : '';

  if (!title || !summary) {
    return jsonResponse({ error: 'Thiếu thông tin bài viết để so khớp kỹ năng.' }, 400);
  }
  if (!rawSkills) {
    return jsonResponse({ error: 'Vui lòng nhập danh sách kỹ năng hoặc tóm tắt CV của bạn.' }, 400);
  }
  if (rawSkills.length > MAX_SKILLS_CHARS) {
    return jsonResponse(
      { error: `Nội dung kỹ năng/CV vượt quá giới hạn ${MAX_SKILLS_CHARS} ký tự.` },
      400,
    );
  }

  const prompt = [
    `Bạn là Chuyên gia Tuyển dụng Kỹ thuật & Cố vấn Nghề nghiệp ngành ${domain} tại Việt Nam.`,
    'Hãy đối chiếu hồ sơ kỹ năng ứng viên với yêu cầu/xu hướng từ bài viết dưới đây:',
    '',
    `[Bài viết - ${domain}]`,
    `Tiêu đề: ${title}`,
    `Tóm tắt: ${summary}`,
    `Thẻ kỹ thuật: ${tags.join(', ') || domain}`,
    '',
    '[Kỹ năng / Tóm tắt CV của ứng viên]',
    rawSkills,
    '',
    'Trả về JSON tiếng Việt khách quan, ngắn gọn:',
    '- match_percentage: Số nguyên từ 0 đến 100 thể hiện mức độ phù hợp.',
    '- matched_skills: Danh sách các kỹ năng/kinh nghiệm ứng viên đã đáp ứng (tối đa 6 mục).',
    '- missing_skills: Danh sách các kỹ năng còn thiếu (Skill Gaps) cần bổ sung (tối đa 6 mục).',
    '- action_advice: 1-2 câu gợi ý hành động cụ thể, thực tế nhất để lấp khoảng trống kỹ năng.',
  ].join('\n');

  try {
    const ai = new GoogleGenAI({ apiKey });
    const response = await ai.models.generateContent({
      model: 'gemini-3.8-flash',
      contents: prompt,
      config: {
        responseMimeType: 'application/json',
        responseSchema: {
          type: Type.OBJECT,
          properties: {
            match_percentage: { type: Type.INTEGER },
            matched_skills: {
              type: Type.ARRAY,
              items: { type: Type.STRING },
            },
            missing_skills: {
              type: Type.ARRAY,
              items: { type: Type.STRING },
            },
            action_advice: { type: Type.STRING },
          },
          required: ['match_percentage', 'matched_skills', 'missing_skills', 'action_advice'],
        },
        temperature: 0.2,
      },
    });

    if (!response.text) {
      return jsonResponse({ error: 'Mô hình AI không trả về kết quả hợp lệ.' }, 502);
    }

    const parsed = JSON.parse(response.text) as {
      match_percentage?: number;
      matched_skills?: string[];
      missing_skills?: string[];
      action_advice?: string;
    };

    const pct =
      typeof parsed.match_percentage === 'number'
        ? Math.min(100, Math.max(0, Math.round(parsed.match_percentage)))
        : 0;

    return jsonResponse(
      {
        match_percentage: pct,
        matched_skills: Array.isArray(parsed.matched_skills) ? parsed.matched_skills : [],
        missing_skills: Array.isArray(parsed.missing_skills) ? parsed.missing_skills : [],
        action_advice: parsed.action_advice || '',
      },
      200,
    );
  } catch (err: unknown) {
    return handleGeminiError(err);
  }
};
