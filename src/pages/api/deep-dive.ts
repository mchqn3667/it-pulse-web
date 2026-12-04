export const prerender = false;

import type { APIRoute } from 'astro';
import { GoogleGenAI, Type } from '@google/genai';
import { getEnv, jsonResponse } from '../../lib/server-utils';

const DOMAIN_PERSONAS: Record<string, string> = {
  'IT & AI':
    'Chuyên gia Kỹ thuật Phần mềm & Hệ thống AI (Software Engineering, Backend, Data Engineering, AI Agents)',
  'Vi mạch':
    'Kiến trúc sư Thiết kế Vi mạch & Bán dẫn (ASIC/FPGA, RTL/Verilog, Verification, EDA, VLSI, TSMC)',
  'Điện':
    'Kỹ sư Hệ thống Điện & Điện tử Công suất (Power Electronics, Smart Grid, PLC/SCADA, Embedded, EV Battery, PCB)',
  'Cơ khí':
    'Kỹ sư Cơ khí Chế tạo & Robot (CAD/CAE/FEA, CNC, Additive Manufacturing, Digital Twin, Robotics, Actuator)',
  'Hàng không':
    'Kỹ sư Hàng không & Vũ trụ (Aerodynamics, Propulsion/Jet Engine, Avionics, UAV/eVTOL, MRO, Airbus/Boeing)',
  'Thiết kế đồ họa':
    'Giám đốc Thiết kế Thương hiệu & Hệ thống Giao diện (Typography, Branding, Design System, Figma, Motion Design, 3D Rendering, UI/UX)',
};

export const POST: APIRoute = async ({ request }) => {
  const apiKey = getEnv('GEMINI_API_KEY');
  if (!apiKey) {
    return jsonResponse({ error: 'Chưa cấu hình GEMINI_API_KEY trên máy chủ.' }, 500);
  }

  let body: { title?: string; summary?: string; tags?: string[]; domain?: string };
  try {
    body = await request.json();
  } catch {
    return jsonResponse({ error: 'Dữ liệu JSON gửi lên không hợp lệ.' }, 400);
  }

  const title = typeof body.title === 'string' ? body.title.trim() : '';
  const summary = typeof body.summary === 'string' ? body.summary.trim() : '';
  const domain = typeof body.domain === 'string' && body.domain.trim() ? body.domain.trim() : 'IT & AI';
  const tags = Array.isArray(body.tags)
    ? body.tags.filter((t): t is string => typeof t === 'string').slice(0, 6)
    : [];

  if (!title || !summary) {
    return jsonResponse({ error: 'Thiếu tiêu đề hoặc tóm tắt bài viết để phân tích.' }, 400);
  }

  const persona = DOMAIN_PERSONAS[domain] || DOMAIN_PERSONAS['IT & AI'];

  const prompt = [
    `Bạn là ${persona} tại Việt Nam.`,
    `Hãy phân tích chuyên sâu bài viết thuộc lĩnh vực "${domain}" dưới đây cho kỹ sư, chuyên viên và sinh viên ngành ${domain}:`,
    `Tiêu đề: ${title}`,
    `Tóm tắt: ${summary}`,
    `Thẻ liên quan: ${tags.join(', ') || domain}`,
    '',
    'Trả về JSON tiếng Việt súc tích, bám sát chuyên môn thực tế của ngành:',
    `- career_impact: Tác động trực tiếp đến cơ hội việc làm, kỹ năng tuyển dụng, mức đãi ngộ hoặc yêu cầu phỏng vấn trong ngành ${domain}.`,
    '- learning_roadmap: Đúng 3 bước hành động cụ thể (step: tên bước ngắn, action: công cụ, tiêu chuẩn, kiến thức hoặc bài tập thực hành cần làm).',
    `- mini_project: Một ý tưởng mini project / đồ án thực chiến thuộc ngành ${domain} có thể đưa vào CV/Portfolio (name, description, tech_stack gồm công cụ/phần mềm/ngôn ngữ đặc thù của ngành).`,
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
