<script lang="ts">
  export interface PaletteAction {
    id: string;
    group: string;
    label: string;
    hint?: string;
    run: () => void;
  }

  interface Props {
    open: boolean;
    actions: PaletteAction[];
    onClose: () => void;
  }

  let { open, actions, onClose }: Props = $props();

  let query = $state('');
  let activeIdx = $state(0);
  let inputEl: HTMLInputElement | undefined = $state();

  let filtered = $derived.by(() => {
    const q = query.trim().toLowerCase();
    if (!q) return actions.slice(0, 24);
    return actions
      .filter((a) => `${a.group} ${a.label} ${a.hint ?? ''}`.toLowerCase().includes(q))
      .slice(0, 24);
  });

  $effect(() => {
    if (open) {
      query = '';
      activeIdx = 0;
      queueMicrotask(() => inputEl?.focus());
    }
  });

  $effect(() => {
    if (activeIdx >= filtered.length) activeIdx = Math.max(0, filtered.length - 1);
  });

  function choose(action: PaletteAction) {
    onClose();
    action.run();
  }
</script>

{#if open}
  <div
    class="modal-backdrop"
    role="presentation"
    onclick={(e) => e.target === e.currentTarget && onClose()}
  >
    <div class="palette" role="dialog" aria-modal="true" aria-label="Command Palette">
      <input
        bind:this={inputEl}
        type="search"
        bind:value={query}
        aria-label="Search commands"
        placeholder="Jump to screen, project, paper, file, or action..."
        onkeydown={(e) => {
          if (e.key === 'Escape') onClose();
          else if (e.key === 'ArrowDown' && filtered.length > 0) {
            e.preventDefault();
            activeIdx = (activeIdx + 1) % filtered.length;
          } else if (e.key === 'ArrowUp' && filtered.length > 0) {
            e.preventDefault();
            activeIdx = (activeIdx - 1 + filtered.length) % filtered.length;
          } else if (e.key === 'Enter' && filtered.length > 0) {
            choose(filtered[activeIdx] ?? filtered[0]);
          }
        }}
      />
      <div class="list" role="listbox" aria-label="Command results">
        {#if filtered.length === 0}
          <p class="empty">No matching commands.</p>
        {:else}
          {#each filtered as item, idx (item.id)}
            <button
              class="item"
              class:selected={idx === activeIdx}
              role="option"
              aria-selected={idx === activeIdx}
              onmouseenter={() => (activeIdx = idx)}
              onclick={() => choose(item)}
            >
              <span class="group">{item.group}</span>
              <span class="label">{item.label}</span>
              {#if item.hint}<span class="hint mono">{item.hint}</span>{/if}
            </button>
          {/each}
        {/if}
      </div>
    </div>
  </div>
{/if}

<style>
  .palette {
    width: min(560px, 94vw);
    background: var(--surface-lowest);
    border: 1px solid var(--border);
    border-radius: 10px;
    overflow: hidden;
    box-shadow: 0 24px 60px rgba(0, 0, 0, 0.45);
    display: flex;
    flex-direction: column;
  }
  .palette input {
    border: none;
    border-bottom: 1px solid var(--border);
    border-radius: 0;
    padding: 0.78rem 0.95rem;
    font-size: 0.9rem;
    background: transparent;
  }
  .list {
    max-height: 360px;
    overflow-y: auto;
    padding: 0.35rem;
    display: flex;
    flex-direction: column;
    gap: 0.15rem;
  }
  .item {
    width: 100%;
    justify-content: flex-start;
    border: none;
    background: transparent;
    padding: 0.48rem 0.65rem;
    border-radius: 6px;
    text-align: left;
  }
  .item:hover,
  .item.selected {
    background: var(--surface-alt);
  }
  .group {
    font-size: 0.68rem;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--accent);
    min-width: 72px;
    font-weight: 600;
  }
  .label {
    flex: 1;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .hint {
    font-size: 0.72rem;
    color: var(--muted);
  }
</style>
