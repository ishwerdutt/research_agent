<script lang="ts">
  import { kgApi, type PendingMerge } from '../api/client';

  interface Props {
    open: boolean;
    merges: PendingMerge[];
    onClose: () => void;
    onResolved: () => void;
  }

  let { open, merges, onClose, onResolved }: Props = $props();

  let busyId = $state<string | null>(null);
  let errorMsg = $state('');

  async function decide(mergeId: string, decision: 'approved_merge' | 'rejected_new_entity') {
    busyId = mergeId;
    errorMsg = '';
    try {
      await kgApi.decideMerge(mergeId, decision);
      onResolved();
    } catch (err) {
      errorMsg = err instanceof Error ? err.message : 'Failed to submit merge decision';
    } finally {
      busyId = null;
    }
  }
</script>

{#if open}
  <div
    class="modal-backdrop"
    role="presentation"
    onclick={(e) => e.target === e.currentTarget && onClose()}
  >
    <div class="modal-box wide" role="dialog" aria-modal="true" aria-label="Entity merge review">
      <header class="modal-header">
        <h3>Ambiguous Entity Merge Review ({merges.length})</h3>
        <button class="ghost" onclick={onClose}>Close</button>
      </header>
      {#if errorMsg}
        <p class="merge-err" role="alert">{errorMsg}</p>
      {/if}
      {#if merges.length === 0}
        <p class="muted">No pending entity merges.</p>
      {:else}
        <div class="merge-list">
          {#each merges as m (m.id)}
            <div class="merge-card">
              <p>
                <strong>{m.candidate_name}</strong> ({m.candidate_type})
                vs. existing <strong>{m.target_canonical_name}</strong>
                — similarity {(m.similarity_score * 100).toFixed(1)}%
              </p>
              <p class="ctx">Context: "{m.candidate_context}"</p>
              {#if m.llm_rationale}
                <p class="ctx">Rationale: {m.llm_rationale}</p>
              {/if}
              <div class="merge-btns">
                <button
                  class="primary"
                  disabled={busyId === m.id}
                  onclick={() => decide(m.id, 'approved_merge')}
                >
                  Approve Merge
                </button>
                <button
                  disabled={busyId === m.id}
                  onclick={() => decide(m.id, 'rejected_new_entity')}
                >
                  Keep Separate
                </button>
              </div>
            </div>
          {/each}
        </div>
      {/if}
    </div>
  </div>
{/if}

<style>
  .wide {
    width: min(580px, 95vw);
    max-height: 82vh;
    overflow-y: auto;
  }
  .modal-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .modal-header h3 {
    margin: 0;
  }
  .merge-err {
    margin: 0;
    padding: 0.45rem 0.65rem;
    border-radius: 6px;
    background: var(--danger-soft);
    border: 1px solid var(--danger);
    color: var(--danger);
    font-size: 0.8rem;
  }
  .merge-list {
    display: flex;
    flex-direction: column;
    gap: 0.65rem;
  }
  .merge-card {
    background: var(--surface-alt);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 0.65rem;
    font-size: 0.82rem;
  }
  .merge-card p {
    margin: 0;
  }
  .ctx {
    color: var(--muted);
    margin: 0.32rem 0 0 !important;
  }
  .merge-btns {
    display: flex;
    gap: 0.5rem;
    margin-top: 0.5rem;
  }
</style>
