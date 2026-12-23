<script lang="ts">
  import type {
    ExecutionSummary,
    ProjectInfo,
    ProjectPaper,
    WorkspaceFileNode
  } from '../api/workbench';
  import Icon from './Icon.svelte';

  interface Props {
    projects: ProjectInfo[];
    activeProject: ProjectInfo | null;
    papers: ProjectPaper[];
    executions: ExecutionSummary[];
    files: WorkspaceFileNode[];
    onNewProject: () => void;
    onImportPaper: () => void;
    onSelectProject: (p: ProjectInfo) => void;
    onOpenPaper: (paper: ProjectPaper) => void;
    onOpenFile: (relPath: string) => void;
    onOpenExperiments: () => void;
  }

  let {
    projects,
    activeProject,
    papers,
    executions,
    files,
    onNewProject,
    onImportPaper,
    onSelectProject,
    onOpenPaper,
    onOpenFile,
    onOpenExperiments
  }: Props = $props();

  function flatten(nodes: WorkspaceFileNode[], out: WorkspaceFileNode[] = []): WorkspaceFileNode[] {
    for (const n of nodes) {
      if (n.is_dir) flatten(n.children, out);
      else out.push(n);
    }
    return out;
  }

  let codeFiles = $derived(
    flatten(files).filter(
      (f) =>
        f.rel_path.startsWith('source/') ||
        f.rel_path.startsWith('tests/') ||
        f.rel_path.startsWith('experiments/')
    )
  );
</script>

<div class="home">
  <header class="hero">
    <div>
      <h1>Research Home</h1>
      <p class="muted">
        {#if activeProject}
          Workspace <span class="mono">{activeProject.project_id}</span> — read papers, explore the knowledge graph, implement &amp; verify code in bwrap.
        {:else}
          Create or select a research project to get started.
        {/if}
      </p>
    </div>
    <div class="hero-actions">
      <button class="primary" onclick={onNewProject}>
        <Icon name="plus" size={14} /> New Project
      </button>
      <button onclick={onImportPaper} disabled={!activeProject}>
        <Icon name="upload" size={14} /> Import Paper
      </button>
    </div>
  </header>

  <section class="block">
    <div class="block-head">
      <h2>Continue Reading</h2>
      <span class="badge neutral">{papers.length} paper{papers.length === 1 ? '' : 's'}</span>
    </div>
    {#if papers.length === 0}
      <div class="card empty-card">
        <p class="muted">No PDFs in this project yet. Import a paper to start reading and citing.</p>
        <button onclick={onImportPaper} disabled={!activeProject}>Import Paper PDF</button>
      </div>
    {:else}
      <div class="paper-grid">
        {#each papers as p (p.document_id)}
          <button class="card paper-card" onclick={() => onOpenPaper(p)}>
            <div class="row-between">
              <span class="mono doc-id">{p.document_id}</span>
              <span class="mono muted">{p.page_count} pp</span>
            </div>
            <strong>{p.title}</strong>
            <span class="muted sec-preview">
              {p.sections?.[0]?.title ?? 'Indexed PDF document'}
            </span>
          </button>
        {/each}
      </div>
    {/if}
  </section>

  <div class="two-col">
    <section class="block">
      <h2>Projects</h2>
      <div class="card list-card">
        {#if projects.length === 0}
          <p class="empty">No projects yet.</p>
        {:else}
          {#each projects.slice(0, 6) as proj (proj.project_id)}
            <button
              class="list-row"
              class:active={activeProject?.project_id === proj.project_id}
              onclick={() => onSelectProject(proj)}
            >
              <span class="mono">{proj.project_id}</span>
              <span class="muted">{proj.metadata.created_at.slice(0, 10)}</span>
            </button>
          {/each}
        {/if}
      </div>
    </section>

    <div class="stack">
      <section class="block">
        <div class="block-head">
          <h2>Recent Executions</h2>
          <button class="ghost" onclick={onOpenExperiments}>View all</button>
        </div>
        <div class="card list-card">
          {#if executions.length === 0}
            <p class="empty">No sandbox runs recorded yet.</p>
          {:else}
            {#each executions.slice(0, 4) as ex (ex.execution_id)}
              {@const passed = ex.verification ? ex.verification.success : ex.exit_code === 0}
              <button class="list-row" onclick={onOpenExperiments}>
                <span class="mono">{ex.execution_id}</span>
                <span class="badge {passed ? 'success' : 'danger'}">
                  {passed ? 'Passed' : 'Failed'} · {ex.duration_seconds.toFixed(2)}s
                </span>
              </button>
            {/each}
          {/if}
        </div>
      </section>

      <section class="block">
        <h2>Workspace Files</h2>
        <div class="card list-card">
          {#if codeFiles.length === 0}
            <p class="empty">No source/test files yet.</p>
          {:else}
            {#each codeFiles.slice(0, 5) as f (f.rel_path)}
              <button class="list-row" onclick={() => onOpenFile(f.rel_path)}>
                <span class="mono">{f.rel_path}</span>
                <span class="accent-link">Open →</span>
              </button>
            {/each}
          {/if}
        </div>
      </section>
    </div>
  </div>
</div>

<style>
  .home {
    height: 100%;
    overflow-y: auto;
    padding: 1.5rem;
    display: flex;
    flex-direction: column;
    gap: 1.5rem;
  }
  .hero {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 1rem;
    flex-wrap: wrap;
  }
  .hero h1 {
    margin: 0 0 0.25rem;
    font-size: 1.5rem;
    font-weight: 600;
  }
  .hero-actions {
    display: flex;
    gap: 0.5rem;
  }
  .block {
    display: flex;
    flex-direction: column;
    gap: 0.6rem;
  }
  .block h2 {
    margin: 0;
    font-size: 0.92rem;
    font-weight: 600;
  }
  .block-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .paper-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
    gap: 0.75rem;
  }
  .paper-card {
    flex-direction: column;
    align-items: flex-start;
    text-align: left;
    gap: 0.4rem;
    padding: 0.95rem;
  }
  .paper-card:hover {
    border-color: var(--accent);
  }
  .row-between {
    width: 100%;
    display: flex;
    justify-content: space-between;
    font-size: 0.75rem;
  }
  .doc-id {
    color: var(--accent);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .sec-preview {
    font-size: 0.78rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    max-width: 100%;
  }
  .two-col {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
    gap: 1rem;
    align-items: start;
  }
  .stack {
    display: flex;
    flex-direction: column;
    gap: 1rem;
  }
  .list-card {
    padding: 0;
    overflow: hidden;
  }
  .list-row {
    width: 100%;
    justify-content: space-between;
    border: none;
    border-bottom: 1px solid var(--border);
    border-radius: 0;
    background: transparent;
    padding: 0.6rem 0.85rem;
    text-align: left;
  }
  .list-row:last-child {
    border-bottom: none;
  }
  .list-row.active {
    background: var(--accent-soft);
  }
  .accent-link {
    color: var(--accent);
    font-size: 0.78rem;
    font-weight: 500;
  }
  .empty-card {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    flex-wrap: wrap;
  }
</style>
