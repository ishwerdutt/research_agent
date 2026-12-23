<script lang="ts">
  import type { ContextualExplanation, KGNodeDTO } from '../api/client';

  interface Props {
    selectedNode: KGNodeDTO | null;
    allNodes?: KGNodeDTO[];
    explanation: ContextualExplanation | null;
    loadingExplain: boolean;
    onAskExplain: (question: string) => void;
    onSelectNode: (nodeId: string) => void;
    onJumpToPage: (docId: string, page: number) => void;
    onIngestCitedPaper: (paperId: string) => void;
    onFindPathTo: (targetId: string) => void;
  }

  let {
    selectedNode,
    allNodes = [],
    explanation,
    loadingExplain,
    onAskExplain,
    onSelectNode,
    onJumpToPage,
    onIngestCitedPaper,
    onFindPathTo
  }: Props = $props();

  let questionInput = $state('');
  let pathTargetId = $state('');
</script>

<section class="panel explorer-panel">
  <header class="panel-header">
    <h2>Contextual Explorer</h2>
    {#if selectedNode}
      <span class="badge info">{selectedNode.entity_type}</span>
    {/if}
  </header>

  {#if !selectedNode}
    <p class="empty">Click any node in the graph or concept/citation in the PDF to inspect its evidence.</p>
  {:else}
    <div class="explorer-body">
      <h3>{selectedNode.title || selectedNode.canonical_name}</h3>

      {#if selectedNode.aliases?.length}
        <p class="aliases mono">Aliases: {selectedNode.aliases.join(', ')}</p>
      {/if}

      {#if selectedNode.entity_type === 'Paper'}
        <div class="meta-box">
          <p><strong>Status:</strong> {selectedNode.ingested ? 'Fully Indexed' : 'Unindexed Citation Stub'}</p>
          {#if selectedNode.publication_year}<p><strong>Year:</strong> {selectedNode.publication_year}</p>{/if}
          {#if selectedNode.doi}<p><strong>DOI:</strong> {selectedNode.doi}</p>{/if}
          {#if selectedNode.abstract}<p class="abstract">{selectedNode.abstract}</p>{/if}
          {#if !selectedNode.ingested}
            <button class="accent" onclick={() => onIngestCitedPaper(selectedNode!.id)}>
              Ingest Cited Paper
            </button>
          {/if}
        </div>
      {:else if selectedNode.description}
        <p class="desc">{selectedNode.description}</p>
      {/if}

      <div class="ask-box">
        <input
          type="text"
          placeholder="Ask about this entity..."
          bind:value={questionInput}
          onkeydown={(e) => e.key === 'Enter' && onAskExplain(questionInput)}
        />
        <button class="primary" disabled={loadingExplain} onclick={() => onAskExplain(questionInput)}>
          {loadingExplain ? 'Thinking...' : 'Explain'}
        </button>
      </div>

      <div class="path-box">
        <input
          type="text"
          list="kg-node-targets"
          placeholder="Pick target entity for path..."
          bind:value={pathTargetId}
          onkeydown={(e) => e.key === 'Enter' && pathTargetId && onFindPathTo(pathTargetId)}
        />
        <datalist id="kg-node-targets">
          {#each allNodes as n (n.id)}
            {#if n.id !== selectedNode.id}
              <option value={n.id}>{n.canonical_name} ({n.entity_type})</option>
            {/if}
          {/each}
        </datalist>
        <button disabled={!pathTargetId} onclick={() => onFindPathTo(pathTargetId)}>Find Path</button>
      </div>

      {#if explanation}
        {#if explanation.uncertainty_notes.length > 0}
          <div class="uncertainty">
            <strong>Uncertainty / Coverage Notes:</strong>
            <ul>
              {#each explanation.uncertainty_notes as note}
                <li>{note}</li>
              {/each}
            </ul>
          </div>
        {/if}

        {#if explanation.generated_explanation}
          <div class="section-block card">
            <h4>Generated Synthesis (AI, Evidence-Grounded)</h4>
            <p class="synth">{explanation.generated_explanation}</p>
          </div>
        {:else if explanation.extracted_facts.length > 0 || explanation.passages.length > 0}
          <div class="section-block card">
            <div class="fact-meta">
              <span class="aliases">Showing raw extracted facts only (AI synthesis not yet requested).</span>
              <button class="accent" disabled={loadingExplain} onclick={() => onAskExplain(questionInput)}>
                {loadingExplain ? 'Synthesizing...' : 'Synthesize with AI'}
              </button>
            </div>
          </div>
        {/if}

        <div class="section-block">
          <h4>Verified Graph Facts ({explanation.extracted_facts.length})</h4>
          {#each explanation.extracted_facts as fact (fact.edge_id)}
            <div class="fact-card">
              <div class="fact-rel">
                <button class="link-btn" onclick={() => onSelectNode(fact.source_id)}>{fact.source_name}</button>
                <span class="badge neutral">{fact.relationship_type}</span>
                <button class="link-btn" onclick={() => onSelectNode(fact.target_id)}>{fact.target_name}</button>
              </div>
              <p class="quote">"{fact.supporting_evidence}"</p>
              <div class="fact-meta mono">
                <span>{fact.section} • p. {fact.page_number ?? '?'}</span>
                <span>{(fact.confidence * 100).toFixed(0)}% {fact.is_inferred ? '(inferred)' : '(explicit)'}</span>
                {#if fact.page_number}
                  <button
                    class="link-btn"
                    onclick={() => onJumpToPage(fact.source_document_id, fact.page_number!)}
                  >
                    Jump to page
                  </button>
                {/if}
              </div>
            </div>
          {/each}
        </div>

        {#if explanation.passages.length > 0}
          <div class="section-block">
            <h4>Supporting Passages ({explanation.passages.length})</h4>
            {#each explanation.passages as p}
              <div class="fact-card">
                <div class="fact-meta">
                  <strong>{p.paper_title || p.document_id}</strong>
                  <button class="link-btn" onclick={() => onJumpToPage(p.document_id, p.page_number)}>
                    p. {p.page_number} ({p.section})
                  </button>
                </div>
                <p class="quote">{p.excerpt}</p>
              </div>
            {/each}
          </div>
        {/if}
      {/if}
    </div>
  {/if}
</section>

<style>
  .explorer-panel {
    display: flex;
    flex-direction: column;
    height: 100%;
    overflow: hidden;
    border-right: none;
    min-width: 0;
  }
  .explorer-body {
    flex: 1;
    overflow-y: auto;
    padding: 0.8rem;
    display: flex;
    flex-direction: column;
    gap: 0.7rem;
  }
  h3 {
    margin: 0;
    font-size: 1.02rem;
  }
  h4 {
    margin: 0 0 0.35rem;
    font-size: 0.74rem;
    text-transform: uppercase;
    letter-spacing: 0.03em;
    color: var(--muted);
  }
  .aliases,
  .desc,
  .abstract,
  .synth {
    margin: 0;
    font-size: 0.82rem;
    color: var(--muted);
    line-height: 1.48;
  }
  .synth {
    color: var(--text);
    white-space: pre-wrap;
  }
  .meta-box,
  .fact-card {
    background: var(--surface-alt);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 0.6rem;
    font-size: 0.8rem;
  }
  .meta-box p {
    margin: 0 0 0.3rem;
  }
  .section-block {
    display: flex;
    flex-direction: column;
    gap: 0.45rem;
  }
  .uncertainty {
    background: var(--warning-soft);
    border: 1px solid var(--warning);
    border-radius: 6px;
    padding: 0.55rem 0.7rem;
    font-size: 0.79rem;
    color: var(--warning);
  }
  .uncertainty ul {
    margin: 0.3rem 0 0;
    padding-left: 1.1rem;
  }
  .ask-box,
  .path-box {
    display: flex;
    gap: 0.35rem;
  }
  .ask-box input,
  .path-box input {
    flex: 1;
    min-width: 0;
  }
  .fact-rel {
    display: flex;
    flex-wrap: wrap;
    gap: 0.3rem;
    align-items: center;
    margin-bottom: 0.25rem;
  }
  .quote {
    margin: 0.2rem 0;
    font-style: italic;
    color: var(--text);
  }
  .fact-meta {
    display: flex;
    justify-content: space-between;
    gap: 0.4rem;
    flex-wrap: wrap;
    font-size: 0.72rem;
    color: var(--muted);
  }
  .link-btn {
    background: none;
    border: none;
    color: var(--accent);
    padding: 0;
    font-size: inherit;
    text-decoration: underline;
  }
</style>
