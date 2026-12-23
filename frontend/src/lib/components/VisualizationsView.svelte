<script lang="ts">
  import { workbenchApi, type WorkspaceFileNode } from '../api/workbench';

  interface Props {
    projectId: string | null;
    files: WorkspaceFileNode[];
  }

  let { projectId, files }: Props = $props();

  function flatten(nodes: WorkspaceFileNode[], out: WorkspaceFileNode[] = []): WorkspaceFileNode[] {
    for (const n of nodes) {
      if (n.is_dir) flatten(n.children, out);
      else out.push(n);
    }
    return out;
  }

  let artifacts = $derived(
    flatten(files).filter((f) => {
      const lower = f.rel_path.toLowerCase();
      return lower.endsWith('.png') || lower.endsWith('.svg') || lower.endsWith('.jpg');
    })
  );

  let selectedPath = $state<string | null>(null);

  $effect(() => {
    if (artifacts.length > 0 && (!selectedPath || !artifacts.some((a) => a.rel_path === selectedPath))) {
      selectedPath = artifacts[0].rel_path;
    } else if (artifacts.length === 0) {
      selectedPath = null;
    }
  });
</script>

<div class="viz">
  <header>
    <h1>Plots &amp; Visualizations</h1>
    <p class="muted">Matplotlib PNGs and SVG diagrams generated inside the project workspace.</p>
  </header>

  <div class="viz-grid">
    <div class="card canvas-card">
      <div class="mono muted">{selectedPath ?? 'No artifact selected'}</div>
      <div class="stage">
        {#if projectId && selectedPath}
          <img
            src={workbenchApi.getRawFileUrl(projectId, selectedPath)}
            alt={selectedPath}
          />
        {:else}
          <p class="muted">No PNG or SVG artifacts found in outputs/ or artifacts/ yet.</p>
        {/if}
      </div>
    </div>

    <div class="card list-card">
      <h2>Generated Artifacts ({artifacts.length})</h2>
      {#if artifacts.length === 0}
        <p class="muted">Ask Athena to generate a plot or diagram.</p>
      {:else}
        <div class="items">
          {#each artifacts as item (item.rel_path)}
            <button
              class="mono item"
              class:active={selectedPath === item.rel_path}
              onclick={() => (selectedPath = item.rel_path)}
            >
              {item.rel_path}
            </button>
          {/each}
        </div>
      {/if}
    </div>
  </div>
</div>

<style>
  .viz {
    height: 100%;
    overflow-y: auto;
    padding: 1.5rem;
    display: flex;
    flex-direction: column;
    gap: 1rem;
  }
  .viz h1 {
    margin: 0 0 0.2rem;
    font-size: 1.4rem;
  }
  .viz-grid {
    display: grid;
    grid-template-columns: 2fr 1fr;
    gap: 1rem;
    min-height: 360px;
  }
  .canvas-card {
    display: flex;
    flex-direction: column;
    gap: 0.65rem;
  }
  .stage {
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 1rem;
    min-height: 280px;
  }
  .stage img {
    max-width: 100%;
    max-height: 460px;
    border-radius: 4px;
  }
  .list-card h2 {
    margin: 0 0 0.7rem;
    font-size: 0.9rem;
  }
  .items {
    display: flex;
    flex-direction: column;
    gap: 0.4rem;
  }
  .item {
    justify-content: flex-start;
    text-align: left;
    font-size: 0.76rem;
    word-break: break-all;
  }
  .item.active {
    border-color: var(--accent);
    color: var(--accent);
    background: var(--accent-soft);
  }
</style>
