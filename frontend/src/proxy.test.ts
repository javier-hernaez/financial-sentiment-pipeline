import { NextRequest } from 'next/server';
import { describe, expect, it } from 'vitest';
import nextConfig from '../next.config.mjs';
import { config, MAX_BODY_BYTES, proxy } from './proxy';

const visit = (path = '/', init: ConstructorParameters<typeof NextRequest>[1] = {}) => proxy(new NextRequest(`https://demo.test${path}`, init));
const policyOf = (response: Response) => response.headers.get('content-security-policy');
const nonceOf = (response: Response) => policyOf(response)?.match(/script-src 'nonce-([^']+)' 'strict-dynamic'(;|$)/)?.[1];

describe('content security policy of the pages', () => {
  it('lets only the scripts of that response run', () => {
    const response = visit();
    expect(nonceOf(response)).toMatch(/^[\w+/=]{24,}$/);
    // What the layout and Next read to mark their scripts
    expect(response.headers.get('x-middleware-request-x-nonce')).toBe(nonceOf(response));
    expect(policyOf(response)).not.toMatch(/script-src[^;]*unsafe/);
    expect(nonceOf(visit())).not.toBe(nonceOf(response));
  });

  it('ignores a nonce chosen by the visitor', () => {
    const response = visit('/', { headers: { 'x-nonce': 'known' } });
    expect(response.headers.get('x-middleware-request-x-nonce')).toBe(nonceOf(response));
  });

  it('covers every page and leaves alone what is not one', () => {
    for (const page of ['/', '/missing', '/apiary', '/docs/other', '/a/b']) expect(nonceOf(visit(page)), page).toBeDefined();
    for (const other of ['/api/gold', '/docs', '/openapi.json', '/icon.svg', '/favicon.ico']) expect(policyOf(visit(other)), other).toBeNull();
  });
});

describe('request bodies', () => {
  const send = (path: string, bytes: number) => visit(path, { method: 'POST', headers: { 'content-length': String(bytes) } }).status;

  it('are refused before Next can cut them, wherever they are sent', () => {
    const matcher = new RegExp(`^${config.matcher}$`);
    for (const path of ['/', '/api/analyze-text', '/api/admin/run-stage', '/docs', '/openapi.json']) {
      expect(matcher.test(path), path).toBe(true);
      expect(send(path, MAX_BODY_BYTES), path).toBe(200);
      expect(send(path, MAX_BODY_BYTES + 1), path).toBe(413);
    }
    expect(nextConfig.experimental.proxyClientMaxBodySize).toBeGreaterThan(MAX_BODY_BYTES);
  });
});
