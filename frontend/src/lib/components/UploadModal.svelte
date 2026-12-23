<script lang="ts">
  import { onDestroy } from 'svelte';
  import { kgApi } from '../api/client';

  interface Props {
    open: boolean;
    onClose: () => void;
    onCompleted: (documentId: string) => void;
    onNeedsReview: () => void;
  }

  let { open, onClose, onCompleted, onNeedsReview }: Props = $props();

  let selectedFile: File | null = $state(null);
  let statusText = $state('');
  let progressPct = $state(0);
  let uploading = $state(false);
  let warnings = $state<string[]>([]);
  let activeEs: EventSource | null = null;

  function teardownStream() {
    activeEs?.close();
    activeEs = null;
  }

  function resetState() {
    selectedFile = null;
    statusText = '';
    progressPct = 0;
    uploading = false;
    warnings = [];
  }

  function closeModal() {
    teardownStream();
    resetState();
    onClose();
  }

  $effect(() => {
    if (!open) {
      teardownStream();
      resetState();
    }
  });

  onDestroy(() => {
    teardownStream();
  });

  function handleFileChange(ev: Event) {
    const input = ev.currentTarget as HTMLInputElement;
    selectedFile = input.files?.[0] ?? null;
  }

  async function submitUpload() {
    if (!selectedFile) return;
    uploading = true;
    warnings = [];
    statusText = 'Uploading PDF...';
    progressPct = 5;
    try {
      const res = await kgApi.uploadPaper(selectedFile);
      if (res.deduplicated) {
        progressPct = 100;
        statusText = `Already indexed (status: ${res.status}).`;
        uploading = false;
        onCompleted(res.document_id);
        return;
      }

      teardownStream();
      activeEs = kgApi.streamJob(
        res.job_id,
        (ev) => {
          if (typeof ev.progress_pct === 'number') progressPct = ev.progress_pct;
          if (Array.isArray(ev.warnings) && ev.warnings.length > 0) {
            warnings = ev.warnings.map(String);
          }
          if (typeof ev.stage === 'string') {
            const done = typeof ev.completed_chunks === 'number' ? ev.completed_chunks : null;
            const total = typeof ev.total_chunks === 'number' ? ev.total_chunks : null;
            statusText =
              done !== null && total !== null
                ? `Stage: ${ev.stage} (${done}/${total} chunks)`
                : `Stage: ${ev.stage}`;
          }
          const isCompleted =
            ev.event === 'completed' || (ev.event === 'snapshot' && ev.status === 'completed');
          const isFailed =
            ev.event === 'failed' || (ev.event === 'snapshot' && ev.status === 'failed');
          const isReview =
            ev.event === 'awaiting_review' ||
            (ev.event === 'snapshot' && ev.status === 'interrupted');
          if (isCompleted) {
            uploading = false;
            teardownStream();
            onCompleted(res.document_id);
          } else if (isReview) {
            uploading = false;
            statusText = 'Paused for ambiguous entity merge review.';
            teardownStream();
            onNeedsReview();
          } else if (isFailed) {
            uploading = false;
            statusText = `Failed: ${String(ev.error ?? 'Unknown error')}`;
            teardownStream();
          }
        },
        () => {
          uploading = false;
          teardownStream();
          statusText = 'Lost progress stream connection. Refresh KG to check status.';
        }
      );
    } catch (err: unknown) {
      uploading = false;
      statusText = err instanceof Error ? err.message : 'Upload failed';
    }
  }
</script>

{#if open}
  <div
    class="modal-backdrop"
    role="presentation"
    onclick={(e) => e.target === e.currentTarget && closeModal()}
  >
    <div class="modal-box" role="dialog" aria-modal="true" aria-label="Ingest PDF into Knowledge Graph">
      <header class="modal-header">
        <h3>Ingest Paper into Knowledge Graph</h3>
        <button class="ghost" onclick={closeModal}>Close</button>
      </header>
      <input type="file" accept="application/pdf" onchange={handleFileChange} />
      {#if statusText}
        <p class="status">{statusText} ({progressPct}%)</p>
        <progress max="100" value={progressPct}></progress>
      {/if}
      {#if warnings.length > 0}
        <div class="warnings">
          <strong>Parser warnings:</strong>
          <ul>
            {#each warnings as w}
              <li>{w}</li>
            {/each}
          </ul>
        </div>
      {/if}
      <div class="modal-actions">
        <button class="primary" disabled={!selectedFile || uploading} onclick={submitUpload}>
          {uploading ? 'Processing...' : 'Start KG Ingestion'}
        </button>
      </div>
    </div>
  </div>
{/if}

<style>
  .modal-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .modal-header h3 {
    margin: 0;
  }
  progress {
    width: 100%;
    accent-color: var(--accent);
  }
  .status {
    margin: 0;
    font-size: 0.82rem;
    color: var(--muted);
  }
  .modal-actions {
    display: flex;
    justify-content: flex-end;
  }
  .warnings {
    font-size: 0.78rem;
    color: var(--warning, #b45309);
    background: color-mix(in srgb, var(--warning, #f59e0b) 10%, transparent);
    border: 1px solid color-mix(in srgb, var(--warning, #f59e0b) 35%, transparent);
    border-radius: 6px;
    padding: 0.5rem 0.65rem;
  }
  .warnings ul {
    margin: 0.25rem 0 0;
    padding-left: 1.1rem;
  }
</style>
