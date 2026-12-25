import { Injectable, inject } from '@angular/core';
import { ApiClientService } from '../api/api-client.service';
import { ApiError, TurnEventFrame, TurnEventPayload, TurnEventType } from '../api/api.models';

export interface StreamHandlers {
  onFrame: (frame: TurnEventFrame) => void;
  onConnected?: () => void;
  onReconnecting?: (attempt: number) => void;
  onResyncRequired?: () => Promise<boolean>;
  onComplete?: (terminal: boolean, doneCompleted: boolean) => void;
  onError?: (err: unknown) => void;
}

const VALID_EVENT_TYPES = new Set<string>([
  'text_delta',
  'progress',
  'approval_required',
  'done',
  'error',
]);

/**
 * Parses SSE frames matching src/ai_assistant/api/events.py format:
 *   id: <int>\nevent: <kind>\ndata: <json>\n\n
 */
export async function readSseStream(
  response: Response,
  onFrame: (frame: TurnEventFrame) => void,
): Promise<void> {
  if (!response.body) return;
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return;
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');

      let boundary: number;
      while ((boundary = buffer.indexOf('\n\n')) >= 0) {
        const rawFrame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);

        let id: string | null = null;
        let eventName = '';
        let dataRaw = '';

        for (const line of rawFrame.split('\n')) {
          if (!line || line.startsWith(':')) continue;
          const sep = line.indexOf(': ');
          if (sep <= 0) continue;
          const key = line.slice(0, sep);
          const val = line.slice(sep + 2);
          if (key === 'id' && /^[0-9]+$/.test(val)) {
            id = val;
          } else if (key === 'event') {
            eventName = val;
          } else if (key === 'data') {
            dataRaw = dataRaw ? `${dataRaw}\n${val}` : val;
          }
        }

        if (eventName && dataRaw && VALID_EVENT_TYPES.has(eventName)) {
          try {
            const payload = JSON.parse(dataRaw) as TurnEventPayload;
            onFrame({ id, event: eventName as TurnEventType, data: payload });
          } catch {
            // Ignore malformed frame JSON rather than crashing stream loop
          }
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}

@Injectable({ providedIn: 'root' })
export class TurnStreamService {
  private readonly api = inject(ApiClientService);
  private controller: AbortController | null = null;

  disconnect(): void {
    this.controller?.abort();
    this.controller = null;
  }

  subscribe(eventsPath: string, handlers: StreamHandlers): AbortController {
    this.disconnect();
    const controller = new AbortController();
    this.controller = controller;

    void this.consume(eventsPath, controller, handlers);
    return controller;
  }

  private async consume(
    eventsPath: string,
    controller: AbortController,
    handlers: StreamHandlers,
  ): Promise<void> {
    let cursor: string | null = null;
    let terminal = false;
    let doneCompleted = false;

    try {
      for (let attempt = 0; attempt < 3 && !controller.signal.aborted; attempt++) {
        try {
          const response = await this.api.openTurnStream(eventsPath, cursor, controller.signal);
          handlers.onConnected?.();

          await readSseStream(response, (frame) => {
            if (controller.signal.aborted) return;
            if (frame.id !== null) cursor = frame.id;
            handlers.onFrame(frame);
            if (frame.event === 'done' || frame.event === 'error') {
              terminal = true;
              doneCompleted = frame.event === 'done' && frame.data.status === 'completed';
            }
          });

          if (controller.signal.aborted) return;
          if (terminal) {
            handlers.onComplete?.(true, doneCompleted);
            return;
          }
        } catch (err) {
          if (controller.signal.aborted) return;
          if (err instanceof ApiError && err.code === 'STREAM_RESYNC_REQUIRED') {
            const shouldContinue = (await handlers.onResyncRequired?.()) ?? false;
            if (!shouldContinue) return;
            cursor = null;
            continue;
          }
          if (err instanceof ApiError && err.status >= 400 && err.status < 500) {
            handlers.onError?.(err);
            return;
          }
        }

        if (!controller.signal.aborted && attempt < 2) {
          handlers.onReconnecting?.(attempt + 1);
          await new Promise<void>((resolve) => setTimeout(resolve, 500 * (attempt + 1)));
        }
      }

      if (!controller.signal.aborted) {
        handlers.onComplete?.(false, false);
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        handlers.onError?.(err);
      }
    } finally {
      if (this.controller === controller) {
        this.controller = null;
      }
    }
  }
}
