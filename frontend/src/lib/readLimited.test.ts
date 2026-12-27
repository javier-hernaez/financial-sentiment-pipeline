import { describe, expect, it } from 'vitest';
import { readLimited } from './readLimited';

const inPieces = (...pieces: Uint8Array[]) =>
  new ReadableStream<Uint8Array>({
    start(controller) {
      pieces.forEach((piece) => controller.enqueue(piece));
      controller.close();
    },
  });

describe('readLimited', () => {
  it('returns the whole text, also when a character arrives split in two', async () => {
    const bytes = new TextEncoder().encode('{"symbol":"ñ"}');
    const middle = bytes.indexOf(0xc3) + 1;
    expect(await readLimited(inPieces(bytes.slice(0, middle), bytes.slice(middle)), 100)).toBe('{"symbol":"ñ"}');
    expect(await readLimited(null, 100)).toBe('');
  });

  it('gives up at the limit, without reading the rest', async () => {
    let sent = 0;
    const endless = new ReadableStream<Uint8Array>({
      pull(controller) {
        sent += 1;
        controller.enqueue(new Uint8Array(10));
      },
    });
    expect(await readLimited(endless, 100)).toBeNull();
    expect(sent).toBeLessThan(15);
    expect(await readLimited(inPieces(new Uint8Array(100)), 100)).toHaveLength(100);
  });
});
