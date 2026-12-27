/**
 * What a page may load and run. Only the scripts that carry the nonce of that very response do anything, so
 * markup that got into the page through a headline, a table or an address would stay inert.
 */
export function contentSecurityPolicy(nonce: string, development = false): string {
  return [
    "default-src 'self'",
    // Next's scripts carry the nonce, and strict-dynamic lets them load the other chunks
    `script-src 'nonce-${nonce}' 'strict-dynamic'${development ? " 'unsafe-eval'" : ''}`,
    `style-src 'self'${development ? " 'unsafe-inline'" : ''}`,
    // React and the charts write style attributes, which cannot run or load anything here
    "style-src-attr 'unsafe-inline'",
    "img-src 'self' data:",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    // Hugging Face Spaces shows the app inside an iframe
    "frame-ancestors 'self' https://huggingface.co https://*.hf.space",
  ].join('; ');
}
