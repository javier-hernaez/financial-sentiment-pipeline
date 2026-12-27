import { readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const SRC = path.resolve(import.meta.dirname, '..');
const css = readFileSync(path.join(SRC, 'app/globals.css'), 'utf8');
const theme = css.slice(css.indexOf('@theme'), css.indexOf('}', css.indexOf('@theme')));
const tokens = css.slice(css.indexOf(':root {'), css.indexOf('}', css.indexOf(':root {')));

const components = readdirSync(SRC, { recursive: true, encoding: 'utf8' })
  .filter((file) => file.endsWith('.tsx'))
  .map((file) => readFileSync(path.join(SRC, file), 'utf8'))
  .join('\n');

describe('colour classes', () => {
  // Tailwind drops a class whose colour it does not know without a word: the cards once lost their background that way
  it.each([...tokens.matchAll(/--([a-z0-9-]+):/g)].map((m) => m[1]))('--%s is in the theme if a class uses it', (name) => {
    const used = new RegExp(`\\b(?:bg|text|border|divide|fill|stroke|ring)-${name}(?![\\w-])`).test(components);
    if (used) expect(theme).toContain(`--color-${name}:`);
  });
});
