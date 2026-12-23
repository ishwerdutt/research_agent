<script lang="ts">
  import cytoscape, { type Core } from 'cytoscape';
  import { onDestroy, onMount } from 'svelte';
  import type { EntityType, KGEdgeDTO, KGNodeDTO } from '../api/client';

  interface Props {
    nodes: KGNodeDTO[];
    edges: KGEdgeDTO[];
    selectedNodeId: string | null;
    highlightedPathIds: string[];
    hasMore: boolean;
    theme?: 'light' | 'dark';
    onSelectNode: (nodeId: string) => void;
    onExpandNode: (nodeId: string) => void;
    onCollapseNode: (nodeId: string) => void;
    onLoadMore: () => void;
    onSearch: (query: string) => void;
    onFilterChange: (entityTypes: string[], relTypes: string[]) => void;
  }

  let {
    nodes,
    edges,
    selectedNodeId,
    highlightedPathIds,
    hasMore,
    theme = 'dark',
    onSelectNode,
    onExpandNode,
    onCollapseNode,
    onLoadMore,
    onSearch,
    onFilterChange
  }: Props = $props();

  const ENTITY_TYPES: EntityType[] = [
    'Paper',
    'Concept',
    'Method',
    'Algorithm',
    'Researcher',
    'Dataset',
    'Institution',
    'Technology',
    'Benchmark'
  ];

  const NODE_COLORS: Record<string, string> = {
    Paper: '#d97706',
    Concept: '#2563eb',
    Method: '#059669',
    Algorithm: '#7c3aed',
    Researcher: '#db2777',
    Dataset: '#0891b2',
    Institution: '#64748b',
    Technology: '#4f46e5',
    Benchmark: '#ca8a04'
  };

  let containerEl: HTMLDivElement | undefined = $state();
  let cy: Core | null = null;
  let searchQuery = $state('');
  let activeEntityTypes = $state<string[]>([]);
  let activeRelTypes = $state<string[]>([]);
  let layoutName = $state<'cose' | 'breadthfirst' | 'concentric'>('cose');
  let lastTopologyKey = '';
  let resizeObserver: ResizeObserver | null = null;

  function buildStyle(mode: 'light' | 'dark') {
    const isDark = mode === 'dark';
    const textCol = isDark ? '#e2e2e9' : '#1a1c1b';
    const bgCol = isDark ? 'rgba(12, 14, 19, 0.85)' : 'rgba(250, 249, 247, 0.9)';
    const edgeCol = isDark ? '#4b5563' : '#9ca3af';
    return [
      {
        selector: 'node',
        style: {
          label: 'data(label)',
          'background-color': 'data(color)',
          color: textCol,
          'text-background-color': bgCol,
          'text-background-opacity': 0.9,
          'text-background-padding': '2px',
          'font-size': '11px',
          'text-wrap': 'wrap',
          'text-max-width': '115px',
          'text-valign': 'bottom',
          'text-margin-y': 5,
          width: 28,
          height: 28,
          'border-width': 2,
          'border-color': isDark ? '#111318' : '#ffffff'
        }
      },
      {
        selector: "node[type = 'Paper']",
        style: { shape: 'round-rectangle', width: 40, height: 30, 'font-weight': 600 }
      },
      {
        selector: 'edge',
        style: {
          label: '',
          width: 1.8,
          'line-color': edgeCol,
          'target-arrow-color': edgeCol,
          'target-arrow-shape': 'triangle',
          'curve-style': 'bezier',
          'font-size': '9px',
          color: isDark ? '#cbd5e1' : '#374151',
          'text-background-color': bgCol,
          'text-background-opacity': 0.9,
          'text-background-padding': '2px'
        }
      },
      {
        selector: "edge[rel = 'CITES']",
        style: { 'line-style': 'dashed', 'line-color': '#d97706', 'target-arrow-color': '#d97706' }
      },
      {
        selector: "edge[rel = 'MENTIONS']",
        style: { 'line-style': 'dotted', width: 1.2, opacity: 0.5 }
      },
      { selector: 'node.dimmed, edge.dimmed', style: { opacity: 0.18 } },
      {
        selector: 'edge.focused-edge',
        style: {
          label: 'data(label)',
          width: 2.4,
          'line-color': '#d97706',
          'target-arrow-color': '#d97706',
          opacity: 1
        }
      },
      {
        selector: 'node.selected',
        style: { 'border-width': 3.5, 'border-color': '#d97706', width: 36, height: 36, opacity: 1 }
      },
      {
        selector: 'node.path-hit, edge.path-hit',
        style: {
          'line-color': '#f59e0b',
          'target-arrow-color': '#f59e0b',
          'border-width': 3.5,
          'border-color': '#f59e0b',
          label: 'data(label)',
          opacity: 1
        }
      }
    ];
  }

  function layoutConfig() {
    if (layoutName === 'breadthfirst') {
      return { name: 'breadthfirst', directed: true, padding: 34, spacingFactor: 1.3, animate: false };
    }
    if (layoutName === 'concentric') {
      return { name: 'concentric', padding: 34, minNodeSpacing: 44, animate: false };
    }
    return { name: 'cose', animate: false, padding: 36, nodeRepulsion: 8500, idealEdgeLength: 120 };
  }

  onMount(() => {
    if (!containerEl) return;
    cy = cytoscape({
      container: containerEl,
      elements: [],
      minZoom: 0.2,
      maxZoom: 3.0,
      wheelSensitivity: 0.25,
      style: buildStyle(theme) as any
    });

    let lastTapId = '';
    let lastTapTs = 0;
    cy.on('tap', 'node', (ev) => {
      const id = ev.target.id();
      const now = Date.now();
      if (id === lastTapId && now - lastTapTs < 350) return;
      lastTapId = id;
      lastTapTs = now;
      onSelectNode(id);
    });
    cy.on('dbltap', 'node', (ev) => onExpandNode(ev.target.id()));
    cy.on('tap', (ev) => {
      if (ev.target === cy) {
        cy?.elements().removeClass('selected path-hit dimmed focused-edge');
      }
    });
    cy.on('mouseover', 'node', (ev) => {
      if (!selectedNodeId) ev.target.connectedEdges().addClass('focused-edge');
    });
    cy.on('mouseout', 'node', () => {
      if (!selectedNodeId) cy?.edges().removeClass('focused-edge');
    });

    resizeObserver = new ResizeObserver(() => {
      cy?.resize();
    });
    resizeObserver.observe(containerEl);
  });

  onDestroy(() => {
    resizeObserver?.disconnect();
    resizeObserver = null;
    cy?.destroy();
    cy = null;
  });

  $effect(() => {
    if (cy) cy.style(buildStyle(theme) as any);
  });

  // Single source of truth: App.svelte controls MENTIONS filtering via the edges prop.
  $effect(() => {
    if (!cy) return;
    const visEdges = edges;
    const connIds = new Set<string>();
    for (const e of visEdges) {
      connIds.add(e.source_id);
      connIds.add(e.target_id);
    }
    if (selectedNodeId) connIds.add(selectedNodeId);
    const visNodes = visEdges.length > 0 ? nodes.filter((n) => connIds.has(n.id)) : nodes;
    const topoKey = `${layoutName}|${visNodes.map((n) => n.id).sort().join(',')}|${visEdges.map((e) => e.id).sort().join(',')}`;
    if (topoKey === lastTopologyKey) return;
    lastTopologyKey = topoKey;

    const nodeIds = new Set(visNodes.map((n) => n.id));
    const elements = [
      ...visNodes.map((n) => ({
        group: 'nodes' as const,
        data: {
          id: n.id,
          label: n.canonical_name,
          type: n.entity_type,
          color: NODE_COLORS[n.entity_type] ?? '#64748b'
        }
      })),
      ...visEdges
        .filter((e) => nodeIds.has(e.source_id) && nodeIds.has(e.target_id))
        .map((e) => ({
          group: 'edges' as const,
          data: {
            id: e.id,
            source: e.source_id,
            target: e.target_id,
            label: e.relationship_type,
            rel: e.relationship_type
          }
        }))
    ];

    cy.elements().remove();
    cy.add(elements);
    if (elements.length > 0) {
      cy.layout(layoutConfig()).run();
      cy.fit(undefined, 32);
    }
    applyFocusClasses();
  });

  function applyFocusClasses() {
    if (!cy) return;
    cy.elements().removeClass('selected path-hit dimmed focused-edge');
    if (selectedNodeId) {
      const sel = cy.getElementById(selectedNodeId);
      if (sel.length > 0) {
        cy.elements().difference(sel.closedNeighborhood()).addClass('dimmed');
        sel.addClass('selected');
        sel.connectedEdges().addClass('focused-edge');
      }
    }
    for (const id of highlightedPathIds) {
      cy.getElementById(id).removeClass('dimmed').addClass('path-hit');
    }
  }

  $effect(() => {
    void selectedNodeId;
    void highlightedPathIds;
    applyFocusClasses();
  });

  function toggleEntityType(t: string) {
    activeEntityTypes = activeEntityTypes.includes(t)
      ? activeEntityTypes.filter((x) => x !== t)
      : [...activeEntityTypes, t];
    onFilterChange(activeEntityTypes, activeRelTypes);
  }
</script>

<section class="panel graph-panel">
  <header class="panel-header">
    <h2>Knowledge Graph</h2>
    <div class="graph-actions">
      <input
        type="search"
        placeholder="Search nodes..."
        bind:value={searchQuery}
        onkeydown={(e) => e.key === 'Enter' && onSearch(searchQuery)}
      />
      <button onclick={() => onSearch(searchQuery)}>Search</button>
      <select bind:value={layoutName} aria-label="Graph layout">
        <option value="cose">Force</option>
        <option value="breadthfirst">Hierarchy</option>
        <option value="concentric">Radial</option>
      </select>
      <button onclick={() => cy?.fit(undefined, 32)}>Fit</button>
      {#if selectedNodeId}
        <button onclick={() => onExpandNode(selectedNodeId!)}>Expand</button>
        <button onclick={() => onCollapseNode(selectedNodeId!)}>Collapse</button>
      {/if}
      {#if hasMore}
        <button class="accent" onclick={onLoadMore}>Load More</button>
      {/if}
    </div>
  </header>

  <div class="filter-bar">
    {#each ENTITY_TYPES as et}
      <button
        class="filter-pill"
        class:active={activeEntityTypes.includes(et)}
        aria-pressed={activeEntityTypes.includes(et)}
        style="--dot: {NODE_COLORS[et]}"
        onclick={() => toggleEntityType(et)}
      >
        <span class="dot"></span>{et}
      </button>
    {/each}
    <span class="mono muted stats">{nodes.length} nodes · {edges.length} edges</span>
  </div>

  <div class="cy-canvas kg-grid-bg" bind:this={containerEl}></div>
</section>

<style>
  .graph-panel {
    display: flex;
    flex-direction: column;
    height: 100%;
    overflow: hidden;
    min-width: 0;
  }
  .graph-actions {
    display: flex;
    gap: 0.3rem;
    align-items: center;
    flex-wrap: wrap;
  }
  .graph-actions input[type='search'] {
    width: 140px;
    padding: 0.25rem 0.45rem;
    font-size: 0.78rem;
  }
  .filter-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.28rem;
    padding: 0.42rem 0.7rem;
    border-bottom: 1px solid var(--border);
    background: var(--surface);
  }
  .stats {
    margin-left: auto;
    font-size: 0.72rem;
  }
  .filter-pill {
    font-size: 0.72rem;
    padding: 0.16rem 0.48rem;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: transparent;
    color: var(--muted);
  }
  .filter-pill.active {
    border-color: var(--accent);
    color: var(--text);
    background: var(--accent-soft);
  }
  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--dot);
  }
  .cy-canvas {
    flex: 1;
    width: 100%;
    min-height: 0;
    background-color: var(--surface-lowest);
  }
</style>
