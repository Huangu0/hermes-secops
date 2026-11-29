import type { WsDownstreamEvent } from '../types';

export interface WsClientCallbacks {
  onEvent: (event: WsDownstreamEvent) => void;
  onConnectionState?: (state: 'connecting' | 'open' | 'reconnecting' | 'closed') => void;
}

/**
 * v1.2 §3.3 Conversation WebSocket Client
 * Connects to platform backend 1:1 WS passthrough with monotonic `after_seq` cursor
 * for lossless replay & active turn resubscription across disconnects.
 */
export class ConversationWsClient {
  private ws: WebSocket | null = null;
  private conversationId: string;
  private lastSeq: number;
  private callbacks: WsClientCallbacks;
  private manualClose = false;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private pingTimer: ReturnType<typeof setInterval> | null = null;
  private reconnectAttempt = 0;

  constructor(
    conversationId: string,
    initialSeq: number,
    callbacks: WsClientCallbacks
  ) {
    this.conversationId = conversationId;
    this.lastSeq = initialSeq;
    this.callbacks = callbacks;
  }

  connect(): void {
    this.manualClose = false;
    this.openSocket();
  }

  updateLastSeq(seq: number): void {
    if (seq > this.lastSeq) {
      this.lastSeq = seq;
    }
  }

  private openSocket(): void {
    this.clearTimers();
    this.callbacks.onConnectionState?.(
      this.reconnectAttempt > 0 ? 'reconnecting' : 'connecting'
    );

    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const url = `${protocol}//${window.location.host}/ws/v1/conversations/${encodeURIComponent(
      this.conversationId
    )}?after_seq=${this.lastSeq}`;

    const socket = new WebSocket(url);
    this.ws = socket;

    socket.onopen = () => {
      if (this.manualClose || this.ws !== socket) return;
      this.reconnectAttempt = 0;
      this.callbacks.onConnectionState?.('open');
      this.pingTimer = setInterval(() => {
        if (this.ws === socket && this.ws.readyState === WebSocket.OPEN) {
          this.ws.send(JSON.stringify({ type: 'ping' }));
        }
      }, 25000);
    };

    socket.onmessage = (evt) => {
      if (this.manualClose || this.ws !== socket) return;
      try {
        const parsed = JSON.parse(evt.data) as WsDownstreamEvent;
        if (typeof parsed.seq === 'number' && parsed.seq > this.lastSeq) {
          this.lastSeq = parsed.seq;
        }
        this.callbacks.onEvent(parsed);
      } catch {
        // ignore malformed frames
      }
    };

    socket.onclose = () => {
      if (this.ws !== socket) return;
      this.clearTimers();
      if (this.manualClose) {
        this.callbacks.onConnectionState?.('closed');
        return;
      }
      this.reconnectAttempt += 1;
      const delay = Math.min(8000, 1000 * this.reconnectAttempt);
      this.callbacks.onConnectionState?.('reconnecting');
      this.reconnectTimer = setTimeout(() => {
        if (!this.manualClose) {
          this.openSocket();
        }
      }, delay);
    };

    socket.onerror = () => {
      // onclose handles backoff reconnect
    };
  }

  sendMessage(text: string): boolean {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      return false;
    }
    this.ws.send(JSON.stringify({ type: 'send_message', text }));
    return true;
  }

  cancelTurn(): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ type: 'cancel' }));
    }
  }

  close(): void {
    this.manualClose = true;
    this.clearTimers();
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
  }

  private clearTimers(): void {
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.pingTimer) {
      clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
  }
}
