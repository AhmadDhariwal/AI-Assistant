import { describe, expect, it } from 'vitest';
import { TurnEventFrame } from '../api/api.models';
import { readSseStream } from './turn-stream.service';

describe('readSseStream', () => {
  it('parses multi-chunk SSE frames including text_delta, progress, and done', async () => {
    const raw = [
      'id: 1\nevent: progress\ndata: {"status":"accepted"}\n\n',
      'id: 2\nevent: text_delta\ndata: {"text":"Hello "}\n\n',
      ':\n\n',
      'id: 3\nevent: text_delta\ndata: {"text":"world"}\n\n',
      'id: 4\nevent: done\ndata: {"status":"completed"}\n\n',
    ].join('');

    const encoder = new TextEncoder();
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        // Split deliberately across arbitrary chunk boundaries
        controller.enqueue(encoder.encode(raw.slice(0, 31)));
        controller.enqueue(encoder.encode(raw.slice(31, 95)));
        controller.enqueue(encoder.encode(raw.slice(95)));
        controller.close();
      },
    });

    const frames: TurnEventFrame[] = [];
    await readSseStream(new Response(stream), (frame) => frames.push(frame));

    expect(frames).toEqual([
      { id: '1', event: 'progress', data: { status: 'accepted' } },
      { id: '2', event: 'text_delta', data: { text: 'Hello ' } },
      { id: '3', event: 'text_delta', data: { text: 'world' } },
      { id: '4', event: 'done', data: { status: 'completed' } },
    ]);
  });
});
