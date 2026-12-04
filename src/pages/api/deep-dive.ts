export const prerender = false;

import type { APIRoute } from 'astro';
import { GoogleGenAI, Type } from '@google/genai';
import { getEnv, jsonResponse } from '../../lib/server-utils';

export const POST: APIRoute = async ({ request }) => {
  const apiKey = getEnv('GEMINI_API_KEY');
  if (!apiKey) {
    return jsonResponse({ error: 'Chưa cấu hình GEMINI_API_KEY trên máy chủ.' }, 500);
  }

  let body: { title?: string; summary?: string; tags?: string[] };
  try {
    body = await request.json();
  } catch {
    return jsonResponse({ error: 'Dữ liệu JSON gửi lên không hợp lệ.' }, 400);
  }

  const title = typeof body.title === 'string' ? body.title.trim() : '';
  const summary = typeof body.summary === 'string' ? body.summary.trim() : '';
  const tags = Array.isArray(body.tags)
    ? body.tags.filter((t): t is string => typeof t === 'string').slice(0, 6)
    : [];

  if (!title || !summary) {
    return jsonResponse({ error: 'Thiếu tiêu đề hoặc tóm tắt bài viết để phân tích.' }, 400);
  }

  const prompt = [
    'Bạn là Senior Engineering Mentor tại Việt Nam. Hãy phân tích sâu tin tức/công nghệ sau cho kỹ sư phần mềm & sinh viên IT:',
    `Tiêu đề: ${title}`,
    `Tóm tắt: ${summary}`,
    `Thẻ liên quan: ${tags.join(', ') || 'IT'}`,
    '',
    'Trả về JSON tiếng Việt súc tích, thực tế:',
    '- career_impact: Tác động trực tiếp đến cơ hội việc làm, mức lương hoặc yêu cầu phỏng vấn.',
    '- learning_roadmap: Đúng 3 bước hành động cụ thể (step: tên bước ngắn, action: việc cần làm/tài liệu/kỹ năng).',
    '- mini_project: Một ý tưởng mini project thực chiến có thể đưa vào CV (name, description, tech_stack).',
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
            career_impact: { type: Type.STRING },
            learning_roadmap: {
              type: Type.ARRAY,
              minItems: 3,
              maxItems: 3,
              items: {
                type: Type.OBJECT,
                properties: {
                  step: { type: Type.STRING },
                  action: { type: Type.STRING },
                },
                required: ['step', 'action'],
              },
            },
            mini_project: {
              type: Type.OBJECT,
              properties: {
                name: { type: Type.STRING },
                description: { type: Type.STRING },
                tech_stack: {
                  type: Type.ARRAY,
                  items: { type: Type.STRING },
                },
              },
              required: ['name', 'description', 'tech_stack'],
            },
          },
          required: ['career_impact', 'learning_roadmap', 'mini_project'],
        },
        temperature: 0.3,
      },
    });

    if (!response.text) {
      return jsonResponse({ error: 'Mô hình AI không trả về nội dung hợp lệ.' }, 502);
    }

    const parsed = JSON.parse(response.text);
    return jsonResponse(parsed, 200);
  } catch (err: unknown) {
    const status = typeof (err as { status?: number })?.status === 'number'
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
};
