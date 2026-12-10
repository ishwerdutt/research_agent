<script lang="ts">
  import * as pdfjsLib from 'pdfjs-dist';
  import pdfWorkerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
  import { kgApi, type PaperHighlight } from '../api/client';

  pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

  interface Props {
    documentId: string | null;
    pageNumber: number;
    highlights: PaperHighlight[];
    onSelectEntity: (entityId: string) => void;
    onPageChange: (page: number) => void;
  }

  let { documentId, pageNumber, highlights, onSelectEntity, onPageChange }: Props = $props();

  let canvasEl: HTMLCanvasElement | undefined = $state();
  let pdfDoc: pdfjsLib.PDFDocumentProxy | null = $state(null);
  let numPages = $state(0);
  let loadError = $state('');

  let pageHighlights = $derived(highlights.filter((h) => h.page_number === pageNumber));

  $effect(() => {
    const docId = documentId;
    if (!docId) {
      pdfDoc = null;
      numPages = 0;
      return;
    }
    let cancelled = false;
    loadError = '';
    const task = pdfjsLib.getDocument(kgApi.getPaperPdfUrl(docId));
    task.promise
      .then((loaded) => {
        if (cancelled) return;
        pdfDoc = loaded;
        numPages = loaded.numPages;
      })
      .catch((err: unknown) => {
        if (!cancelled) loadError = err instanceof Error ? err.message : 'Failed to load PDF';
      });
    return () => {
      cancelled = true;
    };
  });

  $effect(() => {
    const doc = pdfDoc;
    const pageIdx = pageNumber;
    const canvas = canvasEl;
    if (!doc || !canvas || pageIdx < 1 || pageIdx > doc.numPages) return;

    let cancelled = false;
    doc.getPage(pageIdx).then(async (page) => {
      if (cancelled) return;
      const viewport = page.getViewport({ scale: 1.2 });
      canvas.width = viewport.width;
      canvas.height = viewport.height;
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      await page.render({ canvasContext: ctx, viewport }).promise;
    });
    return () => {
      cancelled = true;
    };
  });
</script>

<section class="panel pdf-panel">
  <header class="panel-header">
    <h2>Paper Reader</h2>
    {#if numPages > 0}
      <div class="pager">
        <button disabled={pageNumber <= 1} onclick={() => onPageChange(pageNumber - 1)}>Prev</button>
        <span>{pageNumber} / {numPages}</span>
        <button disabled={pageNumber >= numPages} onclick={() => onPageChange(pageNumber + 1)}>Next</button>
      </div>
    {/if}
  </header>

  {#if !documentId}
    <p class="empty">Upload or select an indexed paper to read and inspect concepts.</p>
  {:else if loadError}
    <p class="error">{loadError}</p>
  {:else}
    <div class="pdf-canvas-wrap">
      <canvas bind:this={canvasEl}></canvas>
    </div>

    <div class="highlights-bar">
      <h3>Concepts & Citations on Page {pageNumber}</h3>
      {#if pageHighlights.length === 0}
        <p class="muted">No extracted entities anchored on this page.</p>
      {:else}
        <div class="chips">
          {#each pageHighlights as hl (hl.edge_id)}
            <button
              class="chip"
              class:citation={hl.relationship_type === 'CITES'}
              title={hl.supporting_evidence}
              onclick={() => onSelectEntity(hl.entity_id)}
            >
              {#if hl.citation_marker}
                <strong>{hl.citation_marker}</strong>
              {/if}
              {hl.entity_name}
              <small>({hl.entity_type ?? hl.relationship_type})</small>
            </button>
          {/each}
        </div>
      {/if}
    </div>
  {/if}
</section>

<style>
  .pdf-panel {
    display: flex;
    flex-direction: column;
    height: 100%;
    overflow: hidden;
  }
  .pdf-canvas-wrap {
    flex: 1;
    overflow: auto;
    padding: 0.75rem;
    background: #14171f;
    display: flex;
    justify-content: center;
    align-items: flex-start;
  }
  canvas {
    max-width: 100%;
    height: auto;
    border-radius: 4px;
    box-shadow: 0 4px 16px rgba(0, 0, 0, 0.4);
  }
  .highlights-bar {
    border-top: 1px solid var(--border);
    padding: 0.65rem 0.75rem;
    max-height: 170px;
    overflow-y: auto;
    background: var(--surface-alt);
  }
  .highlights-bar h3 {
    margin: 0 0 0.45rem;
    font-size: 0.78rem;
    text-transform: uppercase;
    color: var(--muted);
  }
  .chips {
    display: flex;
    flex-wrap: wrap;
    gap: 0.35rem;
  }
  .chip {
    background: #232a3b;
    color: #dbeafe;
    border: 1px solid #3b4b6b;
    border-radius: 999px;
    padding: 0.22rem 0.55rem;
    font-size: 0.75rem;
    cursor: pointer;
  }
  .chip.citation {
    background: #2d2418;
    color: #fde68a;
    border-color: #926c24;
  }
  .pager {
    display: flex;
    align-items: center;
    gap: 0.4rem;
    font-size: 0.8rem;
  }
</style>
