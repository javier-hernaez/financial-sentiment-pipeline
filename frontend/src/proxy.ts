import { NextRequest, NextResponse } from 'next/server';
import { contentSecurityPolicy } from '@/lib/csp';

/** What the API takes as well (src/dashboard/server.py). */
export const MAX_BODY_BYTES = 128 * 1024;

// The API, its documentation and the icons. Any other address is a page, the one for those that do not exist included
const NOT_A_PAGE = /^\/(api\/|docs$|openapi\.json$|icon\.svg$|favicon\.ico$)/;

export function proxy(request: NextRequest) {
  // Next cuts what is longer than proxyClientMaxBodySize and still sends it to the API with its original length. The API
  // would then wait for the rest on a connection that Next reuses, taking the request of the next visitor for it
  if (Number(request.headers.get('content-length')) > MAX_BODY_BYTES) {
    return NextResponse.json({ error: 'Request too large' }, { status: 413 });
  }
  if (NOT_A_PAGE.test(request.nextUrl.pathname)) return NextResponse.next();

  // A new nonce for every page. Its scripts take it from the request and the browser checks it in the response
  const nonce = Buffer.from(crypto.randomUUID()).toString('base64');
  const policy = contentSecurityPolicy(nonce, process.env.NODE_ENV === 'development');

  const headers = new Headers(request.headers);
  headers.set('x-nonce', nonce);
  headers.set('Content-Security-Policy', policy);

  const response = NextResponse.next({ request: { headers } });
  response.headers.set('Content-Security-Policy', policy);
  return response;
}

export const config = { matcher: '/((?!_next/).*)' };
