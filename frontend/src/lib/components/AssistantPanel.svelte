<script lang="ts">
  import type { EvidenceRef, TurnResult } from '../api/workbench';
  import Icon from './Icon.svelte';

  export interface ChatMessage {
    id: string;
    role: 'user' | 'assistant';
    text: string;
    citations?: EvidenceRef[];
    route?: string;
  }

  interface Props {
    contextLabel: string;
    messages: ChatMessage[];
    busy: boolean;
    pendingInterrupt: TurnResult | null;
    onSend: (text: string) => void;
    onNewThread: () => void;
    onApprove: () => void;
    onReject: () => void;
    onSubmitAnswer: (answer: string) => void;
    onJumpToCitation: (cite: EvidenceRef) => void;
    onCopyCode: (code: string) => void;
  }

  let {
    contextLabel,
    messages,
    busy,
    pendingInterrupt,
    onSend,
    onNewThread,
    onApprove,
    onReject,
    onSubmitAnswer,
    onJumpToCitation,
    onCopyCode
  }: Props = $props();

  let draft = $state('');
  let answerInput = $state('');
  let scrollEl: HTMLDivElement | undefined = $state();

  let isApproval = $derived(pendingInterrupt?.status === 'awaiting_approval');
  let isQuestion = $derived(pendingInterrupt?.status === 'awaiting_answer');

  type Block =
    | { kind: 'text'; value: string }
    | { kind: 'code'; lang: string; value: string };

  function parseBlocks(text: string): Block[] {
    const blocks: Block[] = [];
    const regex = /```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g;
    let last = 0;
    let match: RegExpExecArray | null;
    while ((match = regex.exec(text)) !== null) {
      if (match.index > last) {
        blocks.push({ kind: 'text', value: text.slice(last, match.index) });
      }
      blocks.push({ kind: 'code', lang: match[1] || 'text', value: match[2].replace(/\n$/, '') });
      last = regex.lastIndex;
    }
    if (last < text.length) {
      blocks.push({ kind: 'text', value: text.slice(last) });
    }
    return blocks;
  }

  function submit(e: Event) {
    e.preventDefault();
    const cleaned = draft.trim();
    if (!cleaned || busy) return;
    draft = '';
    onSend(cleaned);
  }

  $effect(() => {
    void messages.length;
    void busy;
    queueMicrotask(() => {
      if (scrollEl) scrollEl.scrollTop = scrollEl.scrollHeight;
    });
  });
</script>

<aside class="assistant panel">
  <header class="panel-header">
    <div class="title">
      <Icon name="sparkle" size={15} />
      <h2>Athena Assistant</h2>
    </div>
    <button class="ghost icon-btn" title="New thread" onclick={onNewThread}>
      <Icon name="plus" size={14} />
    </button>
  </header>

  <div class="ctx-row">
    <span class="badge neutral truncate">{contextLabel}</span>
  </div>

  <div class="thread" bind:this={scrollEl}>
    {#if messages.length === 0}
      <div class="welcome">
        <p class="muted">Ask Athena to explain a section, derive equations, implement &amp; test a method, or query the knowledge graph.</p>
        <div class="quick-prompts">
          <button onclick={() => onSend('Summarize the key methodology and assumptions of this paper.')}>
            Summarize paper
          </button>
          <button onclick={() => onSend('Run pytest verification on the current workspace.')}>
            Run tests
          </button>
        </div>
      </div>
    {:else}
      {#each messages as msg (msg.id)}
        <div class="msg {msg.role}">
          {#if msg.role === 'assistant' && msg.route}
            <span class="route-tag mono">{msg.route}</span>
          {/if}
          {#each parseBlocks(msg.text) as block}
            {#if block.kind === 'code'}
              <div class="code-card">
                <div class="code-head mono">
                  <span>{block.lang}</span>
                  <button class="ghost" onclick={() => onCopyCode(block.value)}>
                    <Icon name="copy" size={12} /> Copy
                  </button>
                </div>
                <pre class="mono">{block.value}</pre>
              </div>
            {:else}
              <p class="msg-text">{block.value}</p>
            {/if}
          {/each}

          {#if msg.citations && msg.citations.length > 0}
            <div class="cites">
              {#each msg.citations as cite, idx (`${cite.document_id}-${idx}`)}
                <button class="cite-chip mono" onclick={() => onJumpToCitation(cite)}>
                  [{cite.section}, p.{cite.page_number}]
                </button>
              {/each}
            </div>
          {/if}
        </div>
      {/each}
    {/if}

    {#if busy}
      <div class="thinking muted">
        <span class="pulse"></span> Athena is thinking...
      </div>
    {/if}
  </div>

  {#if pendingInterrupt}
    <div class="interrupt-card">
      <div class="intr-title">
        <Icon name="warning" size={14} />
        <strong>{isApproval ? 'Approval Required' : 'Comprehension Check'}</strong>
      </div>
      {#if isApproval}
        <p class="mono intr-body">
          {Array.isArray(pendingInterrupt.interrupt_payload?.proposed_files)
            ? (pendingInterrupt.interrupt_payload.proposed_files as Array<{ path: string }>)
                .map((f) => f.path)
                .join(', ')
            : JSON.stringify(pendingInterrupt.interrupt_payload)}
        </p>
        <div class="intr-actions">
          <button class="primary" disabled={busy} onclick={onApprove}>Approve &amp; Apply</button>
          <button class="danger" disabled={busy} onclick={onReject}>Reject</button>
        </div>
      {:else if isQuestion}
        <p class="intr-body">
          {String(pendingInterrupt.interrupt_payload?.question ?? 'Please answer to continue.')}
        </p>
        <input
          type="text"
          bind:value={answerInput}
          placeholder="Type your answer..."
          onkeydown={(e) => {
            if (e.key === 'Enter' && answerInput.trim()) {
              onSubmitAnswer(answerInput.trim());
              answerInput = '';
            }
          }}
        />
        <div class="intr-actions">
          <button
            class="primary"
            disabled={busy || !answerInput.trim()}
            onclick={() => {
              onSubmitAnswer(answerInput.trim());
              answerInput = '';
            }}
          >
            Submit Answer
          </button>
        </div>
      {/if}
    </div>
  {/if}

  <form class="composer" onsubmit={submit}>
    <textarea
      rows="2"
      bind:value={draft}
      placeholder="Ask about this paper, code, or graph..."
      onkeydown={(e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
          e.preventDefault();
          submit(e);
        }
      }}
    ></textarea>
    <div class="composer-foot">
      <span class="muted hint">Enter to send · Shift+Enter newline</span>
      <button type="submit" class="primary" disabled={busy || !draft.trim()}>
        <Icon name="send" size={13} /> Send
      </button>
    </div>
  </form>
</aside>

<style>
  .assistant {
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
    border-left: 1px solid var(--border);
    border-right: none;
  }
  .title {
    display: flex;
    align-items: center;
    gap: 0.45rem;
    color: var(--accent);
  }
  .title h2 {
    color: var(--text);
  }
  .ctx-row {
    padding: 0.4rem 0.7rem;
    border-bottom: 1px solid var(--border);
    display: flex;
  }
  .truncate {
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .thread {
    flex: 1;
    overflow-y: auto;
    padding: 0.75rem;
    display: flex;
    flex-direction: column;
    gap: 0.75rem;
  }
  .welcome {
    display: flex;
    flex-direction: column;
    gap: 0.65rem;
  }
  .quick-prompts {
    display: flex;
    flex-direction: column;
    gap: 0.35rem;
  }
  .quick-prompts button {
    justify-content: flex-start;
    font-size: 0.78rem;
  }
  .msg {
    display: flex;
    flex-direction: column;
    gap: 0.45rem;
  }
  .msg.user {
    background: var(--surface-alt);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 0.55rem 0.7rem;
  }
  .route-tag {
    align-self: flex-start;
    font-size: 0.68rem;
    color: var(--accent);
    text-transform: uppercase;
  }
  .msg-text {
    margin: 0;
    white-space: pre-wrap;
    line-height: 1.5;
    font-size: 0.82rem;
  }
  .code-card {
    border: 1px solid var(--border);
    border-radius: 6px;
    overflow: hidden;
    background: var(--surface-lowest);
  }
  .code-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 0.2rem 0.5rem;
    font-size: 0.7rem;
    border-bottom: 1px solid var(--border);
    background: var(--surface-alt);
    color: var(--muted);
  }
  .code-card pre {
    margin: 0;
    padding: 0.55rem 0.65rem;
    overflow-x: auto;
    font-size: 0.75rem;
    line-height: 1.45;
  }
  .cites {
    display: flex;
    flex-wrap: wrap;
    gap: 0.3rem;
  }
  .cite-chip {
    font-size: 0.7rem;
    padding: 0.14rem 0.4rem;
    background: var(--accent-soft);
    border-color: transparent;
    color: var(--accent);
  }
  .thinking {
    display: flex;
    align-items: center;
    gap: 0.45rem;
    font-size: 0.8rem;
  }
  .pulse {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--accent);
    animation: pulse 1.1s ease-in-out infinite;
  }
  @keyframes pulse {
    0%, 100% { opacity: 0.35; transform: scale(0.9); }
    50% { opacity: 1; transform: scale(1.1); }
  }
  .interrupt-card {
    margin: 0 0.65rem 0.55rem;
    padding: 0.65rem;
    border-radius: 8px;
    border: 1px solid var(--accent);
    background: var(--accent-soft);
    display: flex;
    flex-direction: column;
    gap: 0.45rem;
  }
  .intr-title {
    display: flex;
    align-items: center;
    gap: 0.35rem;
    color: var(--accent);
    font-size: 0.82rem;
  }
  .intr-body {
    margin: 0;
    font-size: 0.78rem;
    word-break: break-word;
  }
  .intr-actions {
    display: flex;
    gap: 0.4rem;
  }
  .composer {
    border-top: 1px solid var(--border);
    padding: 0.65rem;
    background: var(--surface-lowest);
    display: flex;
    flex-direction: column;
    gap: 0.45rem;
  }
  .composer textarea {
    resize: none;
    width: 100%;
    font-size: 0.82rem;
  }
  .composer-foot {
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .hint {
    font-size: 0.7rem;
  }
</style>
