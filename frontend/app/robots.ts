import type {MetadataRoute} from 'next'

import {isIndexable, SITE_URL} from '@/lib/site'

/**
 * Content Signals (contentsignals.org): this site permits search indexing, use as AI input
 * (retrieval/grounding) and AI training. Emitted through Next's `other` passthrough (Next 16.3+).
 */
const CONTENT_SIGNAL = {'Content-Signal': 'search=yes, ai-input=yes, ai-train=yes'}

/**
 * AI and search crawlers named explicitly so their access is unambiguous. A crawler that matches
 * a named group ignores the `*` group, so each group repeats the same allow/disallow rules.
 */
const AI_CRAWLERS = [
  'GPTBot',
  'OAI-SearchBot',
  'ChatGPT-User',
  'ClaudeBot',
  'Claude-SearchBot',
  'Claude-User',
  'Google-Extended',
  'PerplexityBot',
  'Perplexity-User',
  'Applebot-Extended',
  'CCBot',
  'Meta-ExternalAgent',
]

const ALLOW = '/'
const DISALLOW = ['/api/', '/studio/']

export default function robots(): MetadataRoute.Robots {
  // Preview and local deployments must never be crawled.
  if (!isIndexable()) {
    return {rules: {userAgent: '*', disallow: '/'}}
  }
  return {
    rules: [
      {userAgent: '*', allow: ALLOW, disallow: DISALLOW, other: CONTENT_SIGNAL},
      ...AI_CRAWLERS.map((userAgent) => ({
        userAgent,
        allow: ALLOW,
        disallow: DISALLOW,
        other: CONTENT_SIGNAL,
      })),
    ],
    sitemap: `${SITE_URL}/sitemap.xml`,
    host: SITE_URL,
  }
}
