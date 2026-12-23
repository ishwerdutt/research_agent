<script lang="ts">
  import {
    workbenchApi,
    type ExecutionDetail,
    type ExecutionSummary
  } from '../api/workbench';
  import Icon from './Icon.svelte';

  interface Props {
    projectId: string | null;
    executions: ExecutionSummary[];
    onRefresh: () => void;
    onError: (msg: string) => void;
  }

  let { projectId, executions, onRefresh, onError }: Props = $props();

  let selectedId = $state<string | null>(null);
  let detail = $state<ExecutionDetail | null>(null);
  let loading = $state(false);
  let logTab = $state<'stdout' | 'stderr' | 'json'>('stdout');
  let detailReqSeq = 0;

  $effect(() => {
    void projectId;
    selectedId = null;
    detail = null;
    loading = false;
  });

  async function openDetail(execId: string) {
    if (!projectId) return;
    const seq = ++detailReqSeq;
    selectedId = execId;
    loading = true;
    try {
      const res = await workbenchApi.getExecutionDetail(projectId, execId);
      if (seq === detailReqSeq) detail = res;
    } catch (err) {
      if (seq === detailReqSeq) {
        onError(err instanceof Error ? err.message : 'Failed to load execution logs');
        detail = null;
      }
    } finally {
      if (seq === detailReqSeq) loading = false;
    }
  }
</script>

<div class="exp-layout">
  <div class="exp-list-pane">
    <header class="head">
      <div>
        <h1>Experiments &amp; Verification</h1>
        <p class="muted">Immutable sandbox evidence bundles from <span class="mono">outputs/evidence.sqlite</span>.</p>
      </div>
      <button onclick={onRefresh}><Icon name="refresh" size={14} /> Refresh</button>
    </header>

    {#if executions.length === 0}
      <div class="card"><p class="muted">No execution records yet. Run tests from Coding Workspace or the Assistant.</p></div>
    {:else}
      <div class="cards">
        {#each executions as ex (ex.execution_id)}
          {@const passed = ex.verification ? ex.verification.success : ex.exit_code === 0}
          <button
            class="card run-card"
            class:selected={selectedId === ex.execution_id}
            onclick={() => openDetail(ex.execution_id)}
          >
            <div class="run-head">
              <strong class="mono">{ex.execution_id}</strong>
              <span class="badge {passed ? 'success' : 'danger'}">
                {passed ? 'PASSED' : 'FAILED'} · {ex.duration_seconds.toFixed(2)}s
              </span>
            </div>
            <div class="mono muted cmd">$ {ex.command.join(' ')}</div>
            <div class="summary">{ex.verification?.summary ?? `exit=${ex.exit_code}`}</div>
          </button>
        {/each}
      </div>
    {/if}
  </div>

  {#if selectedId}
    <aside class="inspector panel">
      <header class="panel-header">
        <h2 class="mono">{selectedId}</h2>
        <button class="ghost icon-btn" onclick={() => { selectedId = null; detail = null; }}>
          <Icon name="close" size={14} />
        </button>
      </header>
      <div class="log-tabs">
        <button class:active={logTab === 'stdout'} onclick={() => (logTab = 'stdout')}>stdout.log</button>
        <button class:active={logTab === 'stderr'} onclick={() => (logTab = 'stderr')}>stderr.log</button>
        <button class:active={logTab === 'json'} onclick={() => (logTab = 'json')}>execution.json</button>
      </div>
      {#if loading}
        <p class="empty">Loading logs...</p>
      {:else if detail}
        <pre class="log-pre mono">{logTab === 'stdout'
            ? detail.stdout || '(empty)'
            : logTab === 'stderr'
            ? detail.stderr || '(empty)'
            : JSON.stringify(detail.execution, null, 2)}</pre>
      {/if}
    </aside>
  {/if}
</div>

<style>
  .exp-layout {
    height: 100%;
    display: flex;
    min-height: 0;
  }
  .exp-list-pane {
    flex: 1;
    overflow-y: auto;
    padding: 1.5rem;
    display: flex;
    flex-direction: column;
    gap: 1rem;
  }
  .head {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 1rem;
  }
  .head h1 {
    margin: 0 0 0.2rem;
    font-size: 1.4rem;
  }
  .cards {
    display: flex;
    flex-direction: column;
    gap: 0.65rem;
  }
  .run-card {
    width: 100%;
    flex-direction: column;
    align-items: flex-start;
    text-align: left;
    gap: 0.35rem;
  }
  .run-card.selected {
    border-color: var(--accent);
  }
  .run-head {
    width: 100%;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .cmd {
    font-size: 0.76rem;
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .summary {
    font-size: 0.82rem;
  }
  .inspector {
    width: min(460px, 44%);
    display: flex;
    flex-direction: column;
    border-left: 1px solid var(--border);
    border-right: none;
    min-height: 0;
  }
  .log-tabs {
    display: flex;
    gap: 0.3rem;
    padding: 0.45rem 0.65rem;
    border-bottom: 1px solid var(--border);
  }
  .log-tabs button.active {
    border-color: var(--accent);
    color: var(--accent);
  }
  .log-pre {
    flex: 1;
    margin: 0;
    padding: 0.75rem;
    overflow: auto;
    font-size: 0.76rem;
    line-height: 1.48;
    background: var(--surface-lowest);
    white-space: pre-wrap;
  }
</style>
