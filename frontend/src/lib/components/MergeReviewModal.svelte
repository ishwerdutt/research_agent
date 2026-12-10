<script lang="ts">
  import { kgApi, type PendingMerge } from '../api/client';

  interface Props {
    open: boolean;
    merges: PendingMerge[];
    onClose: () => void;
    onResolved: () => void;
  }

  let { open, merges, onClose, onResolved }: Props = $props();

  async function decide(mergeId: string, decision: 'approved_merge' | 'rejected_new_entity') {
    await kgApi.decideMerge(mergeId, decision);
    onResolved();
  }
</script>

{#if open}
  <div class="modal-backdrop">
    <div class="modal">
      <header class="modal-header">
        <h3>Ambiguous Entity Merge Review ({merges.length})</h3>
        <button onclick={onClose}>Close</button>
      </header>
      {#if merges.length === 0}
        <p>No pending entity merges.</p>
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
                <button class="primary" onclick={() => decide(m.id, 'approved_merge')}>
                  Approve Merge
                </button>
                <button onclick={() => decide(m.id, 'rejected_new_entity')}>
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
    width: min(560px, 94vw);
    max-height: 82vh;
    overflow-y: auto;
  }
  .modal-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 0.75rem;
  }
  .modal-header h3 {
    margin: 0;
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
    font-size: 0.84rem;
  }
  .ctx {
    color: var(--muted);
    margin: 0.35rem 0;
  }
  .merge-btns {
    display: flex;
    gap: 0.5rem;
    margin-top: 0.5rem;
  }
</style>
