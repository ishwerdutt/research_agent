<script lang="ts">
  import { workbenchApi, type EvidenceRef, type ProjectPaper } from '../api/workbench';
  import Icon from './Icon.svelte';

  interface Props {
    projectId: string | null;
    papers: ProjectPaper[];
    onImportPaper: () => void;
    onJumpToPage: (documentId: string, page: number) => void;
    onError: (msg: string) => void;
  }

  let { projectId, papers, onImportPaper, onJumpToPage, onError }: Props = $props();

  let query = $state('');
  let searching = $state(false);
  let results = $state<EvidenceRef[]>([]);
  let searchReqSeq = 0;

  $effect(() => {
    void projectId;
    results = [];
    searching = false;
  });

  async function runSearch(e: Event) {
    e.preventDefault();
    if (!projectId || !query.trim()) return;
    const seq = ++searchReqSeq;
    searching = true;
    try {
      const res = await workbenchApi.searchPapers(projectId, query.trim(), 8);
      if (seq === searchReqSeq) results = res;
    } catch (err) {
      if (seq === searchReqSeq) {
        onError(err instanceof Error ? err.message : 'Search failed');
      }
    } finally {
      if (seq === searchReqSeq) searching = false;
    }
  }
</script>

<div class="research">
  <header class="head">
    <div>
      <h1>Research Workspace</h1>
      <p class="muted">Compare indexed papers and search section-cited excerpts with BM25 retrieval.</p>
    </div>
    <span class="badge neutral">{papers.length} indexed</span>
  </header>

  <form class="search-bar card" onsubmit={runSearch}>
    <Icon name="search" size={16} />
    <input
      type="text"
      bind:value={query}
      placeholder="Search papers for equations, algorithms, assumptions, or ablations..."
    />
    <button type="submit" class="primary" disabled={!projectId || !query.trim() || searching}>
      {searching ? 'Searching...' : 'Search Sources'}
    </button>
  </form>

  <section class="sec">
    <div class="sec-head">
      <h2>Indexed Paper Matrix</h2>
      <button class="ghost" onclick={onImportPaper} disabled={!projectId}>+ Import Paper</button>
    </div>
    <div class="card matrix-wrap">
      {#if papers.length === 0}
        <p class="empty">Import PDFs into the project to populate the comparison matrix.</p>
      {:else}
        <table>
          <thead>
            <tr>
              <th>Dimension</th>
              {#each papers as p (p.document_id)}
                <th>{p.title}</th>
              {/each}
            </tr>
          </thead>
          <tbody>
            <tr>
              <td class="dim">Scope</td>
              {#each papers as p (p.document_id)}
                <td class="mono">{p.page_count} pages · {p.sections.length} sections</td>
              {/each}
            </tr>
            <tr>
              <td class="dim">Authors</td>
              {#each papers as p (p.document_id)}
                <td>{p.authors.join(', ') || '—'}</td>
              {/each}
            </tr>
            <tr>
              <td class="dim">Key Sections</td>
              {#each papers as p (p.document_id)}
                <td>{p.sections.slice(0, 6).map((s) => s.title).join(', ') || '—'}</td>
              {/each}
            </tr>
          </tbody>
        </table>
      {/if}
    </div>
  </section>

  <section class="sec">
    <h2>Retrieved Evidence Excerpts</h2>
    {#if results.length === 0}
      <div class="card"><p class="muted">Run a search query above to retrieve page-cited passages.</p></div>
    {:else}
      <div class="results">
        {#each results as ref, idx (`${ref.document_id}-${ref.page_number}-${idx}`)}
          <article class="card result-card">
            <div class="result-head">
              <button class="cite-btn mono" onclick={() => onJumpToPage(ref.document_id, ref.page_number)}>
                [{ref.section}, p.{ref.page_number}]
              </button>
              <span class="mono muted">score {ref.score.toFixed(2)}</span>
            </div>
            <p>{ref.excerpt}</p>
          </article>
        {/each}
      </div>
    {/if}
  </section>
</div>

<style>
  .research {
    height: 100%;
    overflow-y: auto;
    padding: 1.5rem;
    display: flex;
    flex-direction: column;
    gap: 1.25rem;
  }
  .head,
  .sec-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 1rem;
  }
  .head h1 {
    margin: 0 0 0.2rem;
    font-size: 1.4rem;
  }
  .sec {
    display: flex;
    flex-direction: column;
    gap: 0.55rem;
  }
  .sec h2 {
    margin: 0;
    font-size: 0.92rem;
  }
  .search-bar {
    display: flex;
    align-items: center;
    gap: 0.65rem;
    padding: 0.55rem 0.75rem;
  }
  .search-bar input {
    flex: 1;
    border: none;
    background: transparent;
    padding: 0.25rem 0;
  }
  .matrix-wrap {
    padding: 0;
    overflow-x: auto;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    text-align: left;
  }
  th,
  td {
    padding: 0.65rem 0.85rem;
    border-bottom: 1px solid var(--border);
    vertical-align: top;
    font-size: 0.82rem;
  }
  th {
    background: var(--surface);
    font-weight: 600;
  }
  tr:last-child td {
    border-bottom: none;
  }
  .dim {
    color: var(--muted);
    font-weight: 600;
    width: 120px;
  }
  .results {
    display: flex;
    flex-direction: column;
    gap: 0.6rem;
  }
  .result-card p {
    margin: 0.45rem 0 0;
    line-height: 1.5;
  }
  .result-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .cite-btn {
    background: var(--accent-soft);
    border-color: transparent;
    color: var(--accent);
    padding: 0.18rem 0.5rem;
    font-size: 0.76rem;
  }
</style>
