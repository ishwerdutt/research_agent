<script lang="ts">
  import type { ProjectInfo, ProjectPaper } from '../api/workbench';
  import Icon from './Icon.svelte';

  interface Props {
    projects: ProjectInfo[];
    activeProject: ProjectInfo | null;
    papers: ProjectPaper[];
    theme: 'light' | 'dark';
    busy: boolean;
    onStartPrompt: (prompt: string, mode: string) => void;
    onOpenWorkbench: (target?: 'home' | 'reader' | 'coding' | 'knowledge') => void;
    onSelectProject: (proj: ProjectInfo) => void;
    onNewProject: () => void;
    onAttachPaper: () => void;
    onToggleTheme: () => void;
  }

  let {
    projects,
    activeProject,
    papers,
    theme,
    busy,
    onStartPrompt,
    onOpenWorkbench,
    onSelectProject,
    onNewProject,
    onAttachPaper,
    onToggleTheme
  }: Props = $props();

  let prompt = $state('');
  let drawerOpen = $state(false);
  let modeIdx = $state(0);
  let inputEl: HTMLTextAreaElement | undefined = $state();

  const MODES = ['Research Mode', 'Coding Mode', 'Knowledge Mode'];

  const STARTERS = [
    {
      icon: 'book',
      label: 'Summarize active paper',
      prompt: 'Give me a structured summary of this paper: core problem, methodology, key equations, and main assumptions.'
    },
    {
      icon: 'compare',
      label: 'Derive key equations',
      prompt: 'Walk me through the core mathematical derivation step by step with intuition for each term.'
    },
    {
      icon: 'code',
      label: 'Implement & test a method',
      prompt: 'Propose a clean Python implementation in source/ and pytest verification suite in tests/ for the main algorithm in this paper.'
    },
    {
      icon: 'hub',
      label: 'Explore knowledge graph',
      prompt: 'Map out the key concepts, methods, and citations in this paper and explain how they connect.'
    }
  ];

  let greeting = $derived.by(() => {
    const h = new Date().getHours();
    if (h < 12) return 'Good morning.';
    if (h < 17) return 'Good afternoon.';
    return 'Good evening.';
  });

  function submit(e?: Event) {
    e?.preventDefault();
    const cleaned = prompt.trim();
    if (!cleaned || busy) {
      inputEl?.focus();
      return;
    }
    const mode = MODES[modeIdx];
    prompt = '';
    onStartPrompt(cleaned, mode);
  }
</script>

<div class="sanctuary">
  <!-- Minimal Top Bar -->
  <header class="top">
    <div class="left-group">
      <button
        type="button"
        class="pill-btn"
        aria-expanded={drawerOpen}
        onclick={() => (drawerOpen = !drawerOpen)}
      >
        <Icon name="book" size={15} />
        <span>Projects</span>
      </button>

      <div class="brand">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" class="mark" aria-hidden="true">
          <path d="M12 3L4 7.5V16.5L12 21L20 16.5V7.5L12 3Z" stroke="currentColor" stroke-width="1.65" stroke-linejoin="round" />
          <path d="M12 8V16M8.5 10.5L12 12.5L15.5 10.5" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
        <span class="brand-name">Athena</span>
      </div>
    </div>

    <div class="right-group">
      <button
        type="button"
        class="pill-status"
        onclick={() => onOpenWorkbench('home')}
        title="Open full Workbench"
      >
        <span class="amber-dot"></span>
        <span>{activeProject?.project_id ?? 'Open Workbench'}</span>
      </button>

      <button
        type="button"
        class="pill-btn ghost-pill"
        onclick={() => onOpenWorkbench('home')}
      >
        Workbench
      </button>

      <button
        type="button"
        class="icon-circle"
        aria-label="Toggle theme"
        title="Toggle light / dark theme"
        onclick={onToggleTheme}
      >
        <Icon name={theme === 'dark' ? 'sun' : 'moon'} size={16} />
      </button>
    </div>
  </header>

  <!-- Centered Editorial Sanctuary -->
  <main class="center-stage">
    <div class="column">
      <section class="intro">
        <span class="eyebrow">
          {#if papers.length > 0}
            {papers.length} paper{papers.length === 1 ? '' : 's'} indexed · {activeProject?.project_id}
          {:else}
            New Research Thread
          {/if}
        </span>
        <h1>{greeting} What shall we research?</h1>
        <p class="subtitle">
          Read papers, untangle derivations, explore knowledge graphs, or implement and verify code in one quiet space.
        </p>
      </section>

      <!-- Elevated Composer Card -->
      <form class="composer" onsubmit={submit}>
        <textarea
          bind:this={inputEl}
          bind:value={prompt}
          rows="3"
          placeholder="Ask Athena anything, paste an equation, or describe what to build..."
          onkeydown={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
              e.preventDefault();
              submit();
            }
          }}
        ></textarea>

        <div class="composer-bar">
          <div class="bar-left">
            <button
              type="button"
              class="icon-circle"
              title="Import PDF paper"
              aria-label="Import PDF paper"
              onclick={onAttachPaper}
            >
              <Icon name="upload" size={16} />
            </button>

            <button
              type="button"
              class="pill-btn soft"
              onclick={() => (modeIdx = (modeIdx + 1) % MODES.length)}
            >
              <Icon name="sparkle" size={14} />
              <span>{MODES[modeIdx]}</span>
            </button>
          </div>

          <div class="bar-right">
            <span class="shortcut mono">Ctrl + Enter</span>
            <button type="submit" class="start-btn" disabled={busy || !activeProject}>
              <span>{busy ? 'Starting...' : 'Start thread'}</span>
              <span aria-hidden="true">→</span>
            </button>
          </div>
        </div>
      </form>

      <!-- Horizontal Starter Chips -->
      <section class="starters" aria-label="Prompt starters">
        {#each STARTERS as s (s.label)}
          <button
            type="button"
            class="starter-chip"
            onclick={() => {
              prompt = s.prompt;
              inputEl?.focus();
            }}
          >
            <span class="chip-icon"><Icon name={s.icon} size={14} /></span>
            <span>{s.label}</span>
          </button>
        {/each}
      </section>

      <!-- Subtle Workspace Jump Links -->
      <div class="quick-links">
        <button type="button" class="text-link" onclick={() => onOpenWorkbench('reader')}>
          Open Paper Reader
        </button>
        <span class="dot-sep">·</span>
        <button type="button" class="text-link" onclick={() => onOpenWorkbench('coding')}>
          Coding Workspace
        </button>
        <span class="dot-sep">·</span>
        <button type="button" class="text-link" onclick={() => onOpenWorkbench('knowledge')}>
          Knowledge Graph
        </button>
      </div>
    </div>
  </main>

  <footer class="foot">
    <p>Local-first research workbench · Select any starter above or begin typing</p>
  </footer>

  <!-- Slide-over Projects & Papers Drawer -->
  {#if drawerOpen}
    <div
      class="drawer-backdrop"
      role="presentation"
      onclick={(e) => e.target === e.currentTarget && (drawerOpen = false)}
    >
      <aside class="drawer" aria-label="Projects and papers">
        <div class="drawer-head">
          <h2>Projects</h2>
          <button
            type="button"
            class="icon-circle"
            aria-label="Close drawer"
            onclick={() => (drawerOpen = false)}
          >
            <Icon name="close" size={15} />
          </button>
        </div>

        <button
          type="button"
          class="primary full-btn"
          onclick={() => {
            drawerOpen = false;
            onNewProject();
          }}
        >
          <Icon name="plus" size={14} /> New Research Project
        </button>

        <nav class="drawer-list">
          {#if projects.length === 0}
            <p class="empty">No projects yet.</p>
          {:else}
            {#each projects as proj (proj.project_id)}
              <button
                type="button"
                class="drawer-item"
                class:active={activeProject?.project_id === proj.project_id}
                onclick={() => {
                  onSelectProject(proj);
                  drawerOpen = false;
                }}
              >
                <span class="item-title mono">{proj.project_id}</span>
                <span class="item-meta">
                  {proj.metadata.paper_title || proj.metadata.name} · {proj.metadata.created_at.slice(0, 10)}
                </span>
              </button>
            {/each}
          {/if}
        </nav>

        <div class="drawer-foot">
          <span>{projects.length} project{projects.length === 1 ? '' : 's'}</span>
          <button
            type="button"
            class="text-link"
            onclick={() => {
              drawerOpen = false;
              onOpenWorkbench('home');
            }}
          >
            Full Workbench →
          </button>
        </div>
      </aside>
    </div>
  {/if}
</div>

<style>
  .sanctuary {
    min-height: 100vh;
    height: 100vh;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    background: var(--bg);
    color: var(--text);
    overflow-y: auto;
    position: relative;
  }
  .top {
    width: 100%;
    padding: 1rem 1.5rem;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
  }
  .left-group,
  .right-group {
    display: flex;
    align-items: center;
    gap: 0.65rem;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 0.45rem;
    padding-left: 0.35rem;
  }
  .mark {
    color: var(--primary);
  }
  :global(:root[data-theme='dark']) .mark {
    color: var(--accent);
  }
  .brand-name {
    font-size: 1.05rem;
    font-weight: 500;
    letter-spacing: -0.01em;
  }
  .pill-btn {
    border-radius: 9999px;
    padding: 0.45rem 0.9rem;
    background: var(--surface-lowest);
    border: 1px solid var(--border);
    color: var(--text);
    font-size: 0.82rem;
    font-weight: 500;
  }
  .pill-btn.soft {
    background: var(--surface);
  }
  .pill-btn.ghost-pill {
    background: transparent;
  }
  .pill-btn:hover {
    background: var(--surface);
    border-color: var(--border-strong);
  }
  .pill-status {
    border-radius: 9999px;
    padding: 0.38rem 0.85rem;
    background: var(--surface);
    border: 1px solid var(--border);
    color: var(--muted);
    font-size: 0.8rem;
    font-weight: 500;
  }
  .amber-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--accent);
  }
  .icon-circle {
    width: 34px;
    height: 34px;
    padding: 0;
    border-radius: 9999px;
    border: 1px solid transparent;
    background: transparent;
    color: var(--muted);
  }
  .icon-circle:hover {
    background: var(--surface);
    color: var(--text);
    border-color: transparent;
  }
  .center-stage {
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 1.5rem 1.5rem 2.5rem;
  }
  .column {
    width: 100%;
    max-width: 740px;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 1.6rem;
  }
  .intro {
    text-align: center;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 0.65rem;
  }
  .eyebrow {
    font-size: 0.78rem;
    font-weight: 500;
    color: var(--muted);
    letter-spacing: 0.01em;
  }
  h1 {
    margin: 0;
    font-size: clamp(1.9rem, 3.6vw, 2.35rem);
    font-weight: 500;
    line-height: 1.18;
    letter-spacing: -0.025em;
    color: var(--text);
  }
  .subtitle {
    margin: 0;
    font-size: 0.96rem;
    line-height: 1.55;
    color: var(--muted);
    max-width: 540px;
  }
  .composer {
    width: 100%;
    background: var(--surface-lowest);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 0.85rem 0.95rem 0.75rem;
    display: flex;
    flex-direction: column;
    gap: 0.75rem;
    box-shadow: 0 2px 10px rgba(0, 0, 0, 0.04);
    transition: border-color 0.12s ease, box-shadow 0.12s ease;
  }
  .composer:focus-within {
    border-color: var(--primary);
    box-shadow: 0 6px 24px rgba(0, 0, 0, 0.07);
  }
  .composer textarea {
    width: 100%;
    border: none;
    background: transparent;
    padding: 0.25rem;
    resize: none;
    font-size: 0.96rem;
    line-height: 1.55;
    outline: none;
  }
  .composer-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding-top: 0.65rem;
    border-top: 1px solid var(--surface-alt);
    gap: 0.5rem;
    flex-wrap: wrap;
  }
  .bar-left,
  .bar-right {
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }
  .shortcut {
    font-size: 0.74rem;
    color: var(--muted);
    padding-right: 0.35rem;
  }
  .start-btn {
    border-radius: 9999px;
    padding: 0.48rem 1.05rem;
    background: var(--primary);
    border-color: var(--primary);
    color: var(--primary-text);
    font-weight: 500;
    font-size: 0.84rem;
  }
  .start-btn:hover:not(:disabled) {
    background: var(--primary-hover);
    border-color: var(--primary-hover);
  }
  .starters {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 0.5rem;
  }
  .starter-chip {
    border-radius: 9999px;
    padding: 0.46rem 0.9rem;
    background: var(--surface);
    border: 1px solid var(--border);
    color: var(--text);
    font-size: 0.8rem;
    font-weight: 500;
  }
  .starter-chip:hover {
    background: var(--surface-alt);
    border-color: var(--border-strong);
  }
  .chip-icon {
    color: var(--primary);
    display: inline-flex;
  }
  :global(:root[data-theme='dark']) .chip-icon {
    color: var(--accent);
  }
  .quick-links {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin-top: -0.4rem;
  }
  .text-link {
    background: transparent;
    border: none;
    padding: 0.15rem 0.25rem;
    color: var(--muted);
    font-size: 0.78rem;
  }
  .text-link:hover {
    color: var(--accent);
    background: transparent;
  }
  .dot-sep {
    color: var(--border-strong);
  }
  .foot {
    padding: 1rem 1.5rem;
    text-align: center;
  }
  .foot p {
    margin: 0;
    font-size: 0.76rem;
    color: var(--muted);
  }
  .drawer-backdrop {
    position: fixed;
    inset: 0;
    z-index: 70;
    background: rgba(0, 0, 0, 0.35);
    display: flex;
  }
  .drawer {
    width: 310px;
    height: 100%;
    background: var(--surface-lowest);
    border-right: 1px solid var(--border);
    padding: 1.25rem;
    display: flex;
    flex-direction: column;
    gap: 1rem;
    box-shadow: 0 20px 50px rgba(0, 0, 0, 0.25);
  }
  .drawer-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .drawer-head h2 {
    margin: 0;
    font-size: 1.1rem;
    font-weight: 500;
  }
  .full-btn {
    width: 100%;
    border-radius: 9999px;
    padding: 0.5rem 0.9rem;
  }
  .drawer-list {
    flex: 1;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
  }
  .drawer-item {
    width: 100%;
    flex-direction: column;
    align-items: flex-start;
    text-align: left;
    border: none;
    background: transparent;
    padding: 0.55rem 0.65rem;
    border-radius: 8px;
    gap: 0.15rem;
  }
  .drawer-item:hover {
    background: var(--surface);
  }
  .drawer-item.active {
    background: var(--surface-variant);
  }
  :global(:root[data-theme='dark']) .drawer-item.active {
    background: var(--surface-alt);
  }
  .item-title {
    font-size: 0.82rem;
    font-weight: 600;
  }
  .item-meta {
    font-size: 0.74rem;
    color: var(--muted);
  }
  .drawer-foot {
    padding-top: 0.75rem;
    border-top: 1px solid var(--border);
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 0.78rem;
    color: var(--muted);
  }
</style>
