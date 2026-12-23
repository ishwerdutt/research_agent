<script lang="ts">
  import type { ExecutionSummary, WorkspaceFileNode } from '../api/workbench';

  interface Props {
    projectId: string | null;
    executions: ExecutionSummary[];
    files: WorkspaceFileNode[];
    logs: string[];
    onOpenExecution?: () => void;
    onRunTests?: () => void;
  }

  let { projectId, executions, files, logs, onOpenExecution, onRunTests }: Props = $props();

  type Tab = 'tests' | 'sandbox' | 'logs' | 'experiments' | 'artifacts' | 'activity';
  let activeTab = $state<Tab>('tests');

  const TABS: Array<{ id: Tab; label: string }> = [
    { id: 'sandbox', label: 'Sandbox' },
    { id: 'logs', label: 'Execution Logs' },
    { id: 'tests', label: 'Test Results' },
    { id: 'experiments', label: 'Experiments' },
    { id: 'artifacts', label: 'Artifacts' },
    { id: 'activity', label: 'Agent Activity' }
  ];

  function flatten(nodes: WorkspaceFileNode[], out: WorkspaceFileNode[] = []): WorkspaceFileNode[] {
    for (const n of nodes) {
      if (n.is_dir) flatten(n.children, out);
      else out.push(n);
    }
    return out;
  }

  let latest = $derived(executions[0] ?? null);
  let latestPassed = $derived(
    latest ? (latest.verification ? latest.verification.success : latest.exit_code === 0) : null
  );
  let artifacts = $derived(
    flatten(files).filter((f) => /\.(png|svg|csv|jpg)$/i.test(f.rel_path))
  );
</script>

<section class="bottom-panel" aria-label="Execution and verification panel">
  <div class="tab-bar">
    <div class="tabs" role="tablist">
      {#each TABS as t (t.id)}
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === t.id}
          class="btab"
          class:active={activeTab === t.id}
          onclick={() => (activeTab = t.id)}
        >
          {t.label}
        </button>
      {/each}
    </div>
    <div class="status mono">
      {#if latest}
        <span class={latestPassed ? 'ok' : 'err'}>
          Exit {latest.exit_code ?? '?'} · {latest.duration_seconds.toFixed(2)}s
        </span>
      {:else}
        <span class="muted">IDLE</span>
      {/if}
    </div>
  </div>

  <div class="body mono">
    {#if activeTab === 'tests'}
      {#if latest}
        <div class="muted">$ {latest.command.join(' ')}</div>
        <div class={latestPassed ? 'ok' : 'err'}>
          {latest.verification?.summary ?? `Exit code ${latest.exit_code}`}
        </div>
        {#if onOpenExecution}
          <button class="ghost open-link" onclick={onOpenExecution}>Open full logs →</button>
        {/if}
      {:else}
        <span class="muted">No pytest verification results recorded yet.</span>
      {/if}
    {:else if activeTab === 'sandbox'}
      <div class="sandbox-row">
        <span class="muted">Approval-gated <span class="mono">bwrap</span> sandbox for project={projectId ?? '-'}.</span>
        {#if onRunTests}
          <button class="ghost open-link" onclick={onRunTests}>Run pytest verification →</button>
        {/if}
        {#if onOpenExecution && latest}
          <button class="ghost open-link" onclick={onOpenExecution}>Inspect latest bundle →</button>
        {/if}
      </div>
      {#if executions.length > 0}
        {#each executions.slice(0, 4) as ex (ex.execution_id)}
          <div class="muted">$ {ex.command.join(' ')} → exit={ex.exit_code} ({ex.duration_seconds.toFixed(2)}s)</div>
        {/each}
      {:else}
        <span class="muted">No sandbox commands executed yet.</span>
      {/if}
    {:else if activeTab === 'logs'}
      {#if executions.length === 0}
        <span class="muted">No execution log summaries recorded yet.</span>
      {:else}
        {#each executions.slice(0, 8) as ex (ex.execution_id)}
          <div class="muted">{ex.execution_id} · exit={ex.exit_code ?? '?'} · {ex.command.join(' ')}</div>
        {/each}
      {/if}
    {:else if activeTab === 'activity'}
      {#if logs.length === 0}
        <span class="muted">Session activity appears here.</span>
      {:else}
        {#each logs as ln}
          <div>{ln}</div>
        {/each}
      {/if}
    {:else if activeTab === 'experiments'}
      {#if executions.length === 0}
        <span class="muted">No recorded experiments yet.</span>
      {:else}
        {#each executions.slice(0, 8) as ex (ex.execution_id)}
          <div>
            {ex.execution_id} | exit={ex.exit_code} | {ex.duration_seconds.toFixed(2)}s | {ex.verification?.summary ?? ''}
          </div>
        {/each}
      {/if}
    {:else if activeTab === 'artifacts'}
      {#if artifacts.length === 0}
        <span class="muted">No PNG/SVG/CSV artifacts found yet.</span>
      {:else}
        {#each artifacts as a (a.rel_path)}
          <div>{a.rel_path}</div>
        {/each}
      {/if}
    {/if}
  </div>
</section>

<style>
  .bottom-panel {
    height: 156px;
    flex-shrink: 0;
    background: var(--surface-lowest);
    border-top: 1px solid var(--border);
    display: flex;
    flex-direction: column;
  }
  .tab-bar {
    height: 32px;
    padding: 0 0.75rem;
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
  }
  .tabs {
    display: flex;
    align-items: center;
    gap: 0.9rem;
    height: 100%;
    overflow-x: auto;
  }
  .btab {
    height: 100%;
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    padding: 0;
    font-size: 0.76rem;
    font-weight: 500;
    color: var(--muted);
    white-space: nowrap;
  }
  .btab:hover {
    background: transparent;
    color: var(--text);
  }
  .btab.active {
    border-bottom-color: var(--accent);
    color: var(--text);
  }
  .status {
    font-size: 0.74rem;
    flex-shrink: 0;
  }
  .body {
    flex: 1;
    overflow-y: auto;
    padding: 0.6rem 0.85rem;
    font-size: 0.76rem;
    line-height: 1.55;
    display: flex;
    flex-direction: column;
    gap: 0.2rem;
  }
  .ok {
    color: var(--success);
  }
  .err {
    color: var(--danger);
  }
  .open-link {
    align-self: flex-start;
    padding: 0.15rem 0;
    color: var(--accent);
    font-size: 0.74rem;
  }
  .sandbox-row {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    flex-wrap: wrap;
    margin-bottom: 0.2rem;
  }
</style>
