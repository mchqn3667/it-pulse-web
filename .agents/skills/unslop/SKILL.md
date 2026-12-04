---
name: unslop
description: Audit and refactor web interfaces to eliminate AI-generated design cliches ("AI slop") and enforce authentic human engineering craftsmanship.
---

# Unslop UI Refactoring Rules

When designing or refactoring any frontend page, strictly eliminate all AI-generated visual and copywriting patterns:

1. **Banned Visual Cliches (Zero Tolerance):**
   - No purple/indigo/cyan gradients (`bg-gradient-to-*` with violet/blue/pink hues).
   - No glowing drop shadows (`shadow-indigo-*`, neon borders, or radial glow blobs).
   - No decorative emojis (`✨`, `🚀`, `🔄`, `⚙️`, `🔖`, `★`) in headings, badges, or buttons — replace all icons with crisp monochrome inline SVGs (`1.5px`–`1.75px` stroke).
   - No generic 3-column symmetric SaaS card grids for dense editorial or technical content.

2. **Authentic Craftsmanship Standards:**
   - Use restrained, high-contrast monochrome surfaces (`#09090B` base, `#111113` elevated surface, `1px solid #27272A` hairline borders).
   - Use sharp, purposeful typography pairing (`Inter` for UI/body, `JetBrains Mono` for metrics, timestamps, categories, and tags).
   - Prioritize scannable information hierarchy, generous negative space, and tactile micro-interactions (`cubic-bezier(0.16, 1, 0.3, 1)`).
