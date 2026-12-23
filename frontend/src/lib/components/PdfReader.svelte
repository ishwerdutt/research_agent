<script lang="ts">
  import * as pdfjsLib from 'pdfjs-dist';
  import pdfWorkerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
  import { kgApi, type PaperHighlight } from '../api/client';
  import type { PaperSection } from '../api/workbench';

  pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

  interface Props {
    documentId: string | null;
    pdfUrl?: string | null;
    title?: string;
    sections?: PaperSection[];
    pageNumber: number;
    highlights: PaperHighlight[];
    onSelectEntity: (entityId: string) => void;
    onPageChange: (page: number) => void;
  }

  let {
    documentId,
    pdfUrl = null,
    title = 'Paper Reader',
    sections = [],
    pageNumber,
    highlights,
    onSelectEntity,
    onPageChange
  }: Props = $props();

  let canvasEl: HTMLCanvasElement | undefined = $state();
  let pdfDoc: pdfjsLib.PDFDocumentProxy | null = $state(null);
  let numPages = $state(0);
  let scale = $state(1.2);
  let viewMode = $state<'pdf' | 'sections'>('pdf');
  let sectionFilter = $state('');
  let loadError = $state('');

  let resolvedUrl = $derived(pdfUrl ?? (documentId ? kgApi.getPaperPdfUrl(documentId) : null));
  let pageHighlights = $derived(highlights.filter((h) => h.page_number === pageNumber));
  let filteredSections = $derived.by(() => {
    const q = sectionFilter.trim().toLowerCase();
    if (!q) return sections;
    return sections.filter((s) => `${s.title} ${s.content}`.toLowerCase().includes(q));
  });

  $effect(() => {
    const url = resolvedUrl;
    pdfDoc = null;
    numPages = 0;
    loadError = '';
    if (!url) return;
    let cancelled = false;
    let loadedDoc: pdfjsLib.PDFDocumentProxy | null = null;
    const task = pdfjsLib.getDocument(url);
    task.promise
      .then((loaded) => {
        if (cancelled) {
          void loaded.destroy();
          return;
        }
        loadedDoc = loaded;
        pdfDoc = loaded;
        numPages = loaded.numPages;
        if (pageNumber > loaded.numPages) onPageChange(1);
      })
      .catch((err: unknown) => {
        if (!cancelled) loadError = err instanceof Error ? err.message : 'Failed to load PDF';
      });
    return () => {
      cancelled = true;
      void task.destroy();
      if (loadedDoc) void loadedDoc.destroy();
    };
  });

  $effect(() => {
    if (viewMode !== 'pdf') return;
    const doc = pdfDoc;
    const pageIdx = pageNumber;
    const zoom = scale;
    const canvas = canvasEl;
    if (!doc || !canvas || pageIdx < 1 || pageIdx > doc.numPages) return;

    let cancelled = false;
    let renderTask: ReturnType<pdfjsLib.PDFPageProxy['render']> | null = null;
    doc
      .getPage(pageIdx)
      .then((page) => {
        if (cancelled) return;
        const dpr = window.devicePixelRatio || 1;
        const cssViewport = page.getViewport({ scale: zoom });
        const hiViewport = page.getViewport({ scale: zoom * dpr });
        canvas.width = Math.floor(hiViewport.width);
        canvas.height = Math.floor(hiViewport.height);
        canvas.style.width = `${Math.floor(cssViewport.width)}px`;
        canvas.style.height = `${Math.floor(cssViewport.height)}px`;
        const ctx = canvas.getContext('2d');
        if (!ctx) return;
        renderTask = page.render({ canvasContext: ctx, viewport: hiViewport });
        return renderTask.promise;
      })
      .catch(() => {
        // Cancelled render task during rapid zoom/page switch
      });
    return () => {
      cancelled = true;
      renderTask?.cancel();
    };
  });

  function jumpPage(raw: string) {
    const n = Number.parseInt(raw, 10);
    if (!Number.isNaN(n) && n >= 1 && (numPages === 0 || n <= numPages)) {
      onPageChange(n);
    }
  }
</script>

<section class="panel pdf-panel">
  <header class="panel-header">
    <h2 class="truncate" title={title}>{title}</h2>
    <div class="toolbar">
      {#if numPages > 0 && viewMode === 'pdf'}
        <div class="pager">
          <button disabled={pageNumber <= 1} onclick={() => onPageChange(pageNumber - 1)}>Prev</button>
          <input
            class="page-num mono"
            type="number"
            min="1"
            max={numPages}
            value={pageNumber}
            onchange={(e) => jumpPage((e.currentTarget as HTMLInputElement).value)}
          />
          <span class="mono muted">/ {numPages}</span>
          <button disabled={pageNumber >= numPages} onclick={() => onPageChange(pageNumber + 1)}>Next</button>
        </div>
        <div class="zoom">
          <button onclick={() => (scale = Math.max(0.6, +(scale - 0.15).toFixed(2)))}>−</button>
          <span class="mono muted">{Math.round(scale * 100)}%</span>
          <button onclick={() => (scale = Math.min(2.4, +(scale + 0.15).toFixed(2)))}>+</button>
        </div>
      {/if}
      {#if sections.length > 0}
        <div class="mode-btns">
          <button class:active={viewMode === 'pdf'} onclick={() => (viewMode = 'pdf')}>PDF</button>
          <button class:active={viewMode === 'sections'} onclick={() => (viewMode = 'sections')}>Sections</button>
        </div>
      {/if}
    </div>
  </header>

  {#if !resolvedUrl}
    <p class="empty">Import or select a paper to read and inspect cited concepts.</p>
  {:else if loadError && viewMode === 'pdf'}
    <p class="error">{loadError}</p>
  {:else if viewMode === 'pdf'}
    <div class="pdf-canvas-wrap">
      <canvas bind:this={canvasEl}></canvas>
    </div>
  {:else}
    <div class="sections-wrap">
      <input
        type="search"
        bind:value={sectionFilter}
        placeholder="Filter paper sections..."
      />
      {#each filteredSections as sec (sec.section_id)}
        <article class="card sec-card">
          <div class="sec-head">
            <strong>{sec.title}</strong>
            <button
              class="mono jump-btn"
              onclick={() => {
                onPageChange(sec.page_start);
                viewMode = 'pdf';
              }}
            >
              p.{sec.page_start}–{sec.page_end}
            </button>
          </div>
          <p>{sec.content || '(No extracted text for this section)'}</p>
        </article>
      {/each}
    </div>
  {/if}

  {#if resolvedUrl}
    <div class="highlights-bar">
      <h3>KG Concepts &amp; Citations on Page {pageNumber}</h3>
      {#if pageHighlights.length === 0}
        <p class="muted">No extracted KG entities anchored on this page yet.</p>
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
    min-width: 0;
  }
  .truncate {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .toolbar,
  .pager,
  .zoom,
  .mode-btns {
    display: flex;
    align-items: center;
    gap: 0.3rem;
    flex-wrap: wrap;
  }
  .page-num {
    width: 48px;
    padding: 0.2rem 0.3rem;
    text-align: center;
  }
  .mode-btns button.active {
    border-color: var(--accent);
    color: var(--accent);
  }
  .pdf-canvas-wrap {
    flex: 1;
    overflow: auto;
    display: flex;
    justify-content: center;
    align-items: flex-start;
    padding: 0.9rem;
    background: var(--bg);
  }
  canvas {
    box-shadow: 0 6px 24px rgba(0, 0, 0, 0.3);
    border-radius: 4px;
    background: #ffffff;
  }
  .sections-wrap {
    flex: 1;
    overflow-y: auto;
    padding: 0.9rem;
    display: flex;
    flex-direction: column;
    gap: 0.7rem;
    background: var(--bg);
  }
  .sec-card p {
    margin: 0.45rem 0 0;
    white-space: pre-wrap;
    line-height: 1.5;
  }
  .sec-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 0.5rem;
  }
  .jump-btn {
    padding: 0.14rem 0.45rem;
    font-size: 0.72rem;
    background: var(--accent-soft);
    color: var(--accent);
    border-color: transparent;
  }
  .highlights-bar {
    border-top: 1px solid var(--border);
    padding: 0.55rem 0.75rem;
    background: var(--surface);
    max-height: 130px;
    overflow-y: auto;
  }
  .highlights-bar h3 {
    margin: 0 0 0.35rem;
    font-size: 0.76rem;
    text-transform: uppercase;
    letter-spacing: 0.03em;
    color: var(--muted);
  }
  .chips {
    display: flex;
    flex-wrap: wrap;
    gap: 0.32rem;
  }
  .chip {
    background: var(--info-soft);
    border: 1px solid color-mix(in srgb, var(--info) 45%, transparent);
    color: var(--info);
    border-radius: 999px;
    font-size: 0.74rem;
    padding: 0.18rem 0.55rem;
  }
  .chip.citation {
    background: var(--accent-soft);
    border-color: color-mix(in srgb, var(--accent) 50%, transparent);
    color: var(--accent);
  }
</style>
