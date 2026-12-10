<script lang="ts">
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
  let activeEs: EventSource | null = null;

  function handleFileChange(ev: Event) {
    const input = ev.currentTarget as HTMLInputElement;
    selectedFile = input.files?.[0] ?? null;
  }

  async function submitUpload() {
    if (!selectedFile) return;
    uploading = true;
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

      activeEs?.close();
      activeEs = kgApi.streamJob(res.job_id, (ev) => {
        if (typeof ev.progress_pct === 'number') progressPct = ev.progress_pct;
        if (typeof ev.stage === 'string') statusText = `Stage: ${ev.stage}`;
        if (ev.event === 'completed') {
          uploading = false;
          activeEs?.close();
          onCompleted(res.document_id);
        } else if (ev.event === 'awaiting_review') {
          uploading = false;
          statusText = 'Paused for ambiguous entity merge review.';
          activeEs?.close();
          onNeedsReview();
        } else if (ev.event === 'failed') {
          uploading = false;
          statusText = `Failed: ${String(ev.error ?? 'Unknown error')}`;
          activeEs?.close();
        }
      });
    } catch (err: unknown) {
      uploading = false;
      statusText = err instanceof Error ? err.message : 'Upload failed';
    }
  }
</script>

{#if open}
  <div class="modal-backdrop">
    <div class="modal">
      <header class="modal-header">
        <h3>Ingest Academic Paper (PDF)</h3>
        <button onclick={() => { activeEs?.close(); onClose(); }}>Close</button>
      </header>
      <input type="file" accept="application/pdf" onchange={handleFileChange} />
      {#if statusText}
        <p class="status">{statusText} ({progressPct}%)</p>
        <progress max="100" value={progressPct}></progress>
      {/if}
      <div class="modal-actions">
        <button class="primary" disabled={!selectedFile || uploading} onclick={submitUpload}>
          {uploading ? 'Processing...' : 'Start Ingestion'}
        </button>
      </div>
    </div>
  </div>
{/if}

<style>
  .modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.65);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 50;
  }
  .modal {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 1rem;
    width: min(440px, 92vw);
    display: flex;
    flex-direction: column;
    gap: 0.75rem;
  }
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
  }
  .status {
    margin: 0;
    font-size: 0.85rem;
    color: var(--muted);
  }
  .modal-actions {
    display: flex;
    justify-content: flex-end;
  }
</style>
