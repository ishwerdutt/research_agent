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

  onMount(() => {
    if (!containerEl) return;
    cy = cytoscape({
      container: containerEl,
      elements: [],
      layout: { name: 'cose', animate: false },
      style: [
        {
          selector: 'node',
          style: {
            label: 'data(label)',
            'background-color': 'data(color)',
            color: '#e5e7eb',
            'font-size': '11px',
            'text-valign': 'bottom',
            'text-margin-y': 5,
            width: 28,
            height: 28
          }
        },
        {
          selector: 'node.selected',
          style: {
            'border-width': 3,
            'border-color': '#fbbf24'
          }
        },
        {
          selector: 'node.path-hit, edge.path-hit',
          style: {
            'line-color': '#f59e0b',
            'target-arrow-color': '#f59e0b',
            'border-width': 3,
            'border-color': '#f59e0b'
          }
        },
        {
          selector: 'edge',
          style: {
            label: 'data(label)',
            width: 1.8,
            'line-color': '#475569',
            'target-arrow-color': '#475569',
            'target-arrow-shape': 'triangle',
            'curve-style': 'bezier',
            'font-size': '9px',
            color: '#94a3b8'
          }
        }
      ]
    });

    cy.on('tap', 'node', (ev) => {
      onSelectNode(ev.target.id());
    });
    cy.on('dbltap', 'node', (ev) => {
      onExpandNode(ev.target.id());
    });
  });

  onDestroy(() => {
    cy?.destroy();
    cy = null;
  });

  $effect(() => {
    if (!cy) return;
    const nodeIds = new Set(nodes.map((n) => n.id));
    const elements = [
      ...nodes.map((n) => ({
        group: 'nodes' as const,
        data: {
          id: n.id,
          label: n.canonical_name,
          color: NODE_COLORS[n.entity_type] ?? '#64748b'
        }
      })),
      ...edges
        .filter((e) => nodeIds.has(e.source_id) && nodeIds.has(e.target_id))
        .map((e) => ({
          group: 'edges' as const,
          data: {
            id: e.id,
            source: e.source_id,
            target: e.target_id,
            label: e.relationship_type
          }
        }))
    ];

    cy.elements().remove();
    cy.add(elements);
    if (elements.length > 0) {
      cy.layout({ name: 'cose', animate: false, padding: 30 }).run();
    }
  });

  $effect(() => {
    if (!cy) return;
    cy.elements().removeClass('selected path-hit');
    if (selectedNodeId) {
      cy.getElementById(selectedNodeId).addClass('selected');
    }
    for (const id of highlightedPathIds) {
      cy.getElementById(id).addClass('path-hit');
    }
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
      <button onclick={() => cy?.fit(undefined, 30)}>Fit</button>
      {#if selectedNodeId}
        <button onclick={() => onExpandNode(selectedNodeId!)}>Expand</button>
        <button onclick={() => onCollapseNode(selectedNodeId!)}>Collapse</button>
      {/if}
      {#if hasMore}
        <button onclick={onLoadMore}>Load More</button>
      {/if}
    </div>
  </header>

  <div class="filter-bar">
    {#each ENTITY_TYPES as et}
      <button
        class="filter-pill"
        class:active={activeEntityTypes.includes(et)}
        style="--dot: {NODE_COLORS[et]}"
        onclick={() => toggleEntityType(et)}
      >
        <span class="dot"></span>{et}
      </button>
    {/each}
  </div>

  <div class="cy-canvas" bind:this={containerEl}></div>
</section>

<style>
  .graph-panel {
    display: flex;
    flex-direction: column;
    height: 100%;
    overflow: hidden;
  }
  .graph-actions {
    display: flex;
    gap: 0.35rem;
    align-items: center;
    flex-wrap: wrap;
  }
  .graph-actions input {
    background: #0f131a;
    border: 1px solid var(--border);
    color: var(--text);
    padding: 0.25rem 0.5rem;
    border-radius: 4px;
    font-size: 0.8rem;
  }
  .filter-bar {
    display: flex;
    flex-wrap: wrap;
    gap: 0.3rem;
    padding: 0.45rem 0.75rem;
    border-bottom: 1px solid var(--border);
    background: var(--surface-alt);
  }
  .filter-pill {
    display: inline-flex;
    align-items: center;
    gap: 0.3rem;
    font-size: 0.72rem;
    padding: 0.18rem 0.48rem;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: transparent;
    color: var(--muted);
    cursor: pointer;
  }
  .filter-pill.active {
    border-color: #f59e0b;
    color: var(--text);
    background: #1f2937;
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
    background: #0d1017;
  }
</style>
