<script lang="ts">
  import {
    workbenchApi,
    type PatchDiff,
    type ProposedFilePatch,
    type WorkspaceFileNode
  } from '../api/workbench';
  import Icon from './Icon.svelte';

  interface Props {
    projectId: string | null;
    files: WorkspaceFileNode[];
    activeFile: string | null;
    fileContent: string;
    dirty: boolean;
    pendingPatches: ProposedFilePatch[];
    awaitingApproval: boolean;
    busy: boolean;
    onSelectFile: (relPath: string) => void;
    onContentChange: (content: string) => void;
    onSave: () => void;
    onRunTests: () => void;
    onApprove: () => void;
    onReject: () => void;
    onError: (msg: string) => void;
  }

  let {
    projectId,
    files,
    activeFile,
    fileContent,
    dirty,
    pendingPatches,
    awaitingApproval,
    busy,
    onSelectFile,
    onContentChange,
    onSave,
    onRunTests,
    onApprove,
    onReject,
    onError
  }: Props = $props();

  let editorMode = $state<'code' | 'diff'>('code');
  let selectedPatchIdx = $state(0);
  let activeDiff = $state<PatchDiff | null>(null);
  let loadingDiff = $state(false);
  let gutterEl: HTMLDivElement | undefined = $state();
  let textareaEl: HTMLTextAreaElement | undefined = $state();

  let lineCount = $derived(Math.max(1, fileContent.split('\n').length));
  let lineNumbers = $derived(Array.from({ length: lineCount }, (_, i) => i + 1));

  function flatten(nodes: WorkspaceFileNode[], out: { node: WorkspaceFileNode; depth: number }[] = [], depth = 0) {
    for (const node of nodes) {
      out.push({ node, depth });
      if (node.is_dir) flatten(node.children, out, depth + 1);
    }
    return out;
  }

  let flatTree = $derived(flatten(files));

  $effect(() => {
    if (pendingPatches.length > 0 && awaitingApproval) {
      editorMode = 'diff';
      selectedPatchIdx = 0;
    }
  });

  $effect(() => {
    const pid = projectId;
    const patch = pendingPatches[selectedPatchIdx];
    if (editorMode !== 'diff' || !pid || !patch) {
      activeDiff = null;
      return;
    }
    let cancelled = false;
    loadingDiff = true;
    workbenchApi
      .previewDiff(pid, patch.path, patch.content)
      .then((res) => {
        if (!cancelled) activeDiff = res;
      })
      .catch((err: unknown) => {
        if (!cancelled) onError(err instanceof Error ? err.message : 'Failed to compute diff');
      })
      .finally(() => {
        if (!cancelled) loadingDiff = false;
      });
    return () => {
      cancelled = true;
    };
  });

  function syncScroll() {
    if (gutterEl && textareaEl) {
      gutterEl.scrollTop = textareaEl.scrollTop;
    }
  }

  function handleEditorKeydown(e: KeyboardEvent) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
      e.preventDefault();
      if (activeFile) onSave();
      return;
    }
    if (e.key === 'Tab' && textareaEl) {
      e.preventDefault();
      const start = textareaEl.selectionStart;
      const end = textareaEl.selectionEnd;
      const next = `${fileContent.slice(0, start)}    ${fileContent.slice(end)}`;
      onContentChange(next);
      queueMicrotask(() => {
        if (textareaEl) {
          textareaEl.selectionStart = textareaEl.selectionEnd = start + 4;
        }
      });
    }
  }

  function diffLineClass(line: string): string {
    if (line.startsWith('+++') || line.startsWith('---')) return 'diff-meta';
    if (line.startsWith('@@')) return 'diff-hunk';
    if (line.startsWith('+')) return 'diff-add';
    if (line.startsWith('-')) return 'diff-del';
    return '';
  }
</script>

<div class="coding-layout">
  <aside class="file-tree panel">
    <header class="panel-header">
      <h2>Files</h2>
      <span class="mono muted">{flatTree.filter((i) => !i.node.is_dir).length}</span>
    </header>
    <div class="tree-scroll">
      {#if flatTree.length === 0}
        <p class="empty">No files in workspace.</p>
      {:else}
        {#each flatTree as { node, depth } (node.rel_path)}
          {#if node.is_dir}
            <div class="tree-dir mono" style="padding-left: {8 + depth * 12}px">
              <Icon name="folder" size={13} />
              <span>{node.name}/</span>
            </div>
          {:else}
            <button
              class="tree-file mono"
              class:active={activeFile === node.rel_path}
              style="padding-left: {10 + depth * 12}px"
              onclick={() => {
                editorMode = 'code';
                onSelectFile(node.rel_path);
              }}
            >
              <Icon name="file" size={13} />
              <span class="truncate">{node.name}</span>
            </button>
          {/if}
        {/each}
      {/if}
    </div>
  </aside>

  <section class="editor-col">
    <header class="editor-bar">
      <div class="file-title mono">
        {#if activeFile}
          <span>{activeFile}</span>
          {#if dirty}<span class="dirty-dot" title="Unsaved changes">●</span>{/if}
        {:else}
          <span class="muted">No file selected</span>
        {/if}
      </div>
      <div class="editor-actions">
        <button class:tab-active={editorMode === 'code'} onclick={() => (editorMode = 'code')}>
          Code
        </button>
        <button class:tab-active={editorMode === 'diff'} onclick={() => (editorMode = 'diff')}>
          Diff {#if pendingPatches.length > 0}({pendingPatches.length}){/if}
        </button>
        <button class="primary" disabled={!activeFile || !dirty} onclick={onSave}>
          <Icon name="save" size={13} /> Save
        </button>
        <button disabled={!projectId || busy} onclick={onRunTests}>
          <Icon name="play" size={13} /> Run Tests
        </button>
      </div>
    </header>

    {#if awaitingApproval && pendingPatches.length > 0}
      <div class="approval-banner">
        <div>
          <strong>Proposed Change · Approval Required</strong>
          <span class="muted mono">
            {pendingPatches.map((p) => p.path).join(', ')}
          </span>
        </div>
        <div class="banner-btns">
          <button class="primary" disabled={busy} onclick={onApprove}>Approve &amp; Apply</button>
          <button class="danger" disabled={busy} onclick={onReject}>Reject</button>
        </div>
      </div>
    {/if}

    {#if editorMode === 'code'}
      <div class="editor-surface">
        <div class="gutter mono" bind:this={gutterEl} aria-hidden="true">
          {#each lineNumbers as ln}
            <div>{ln}</div>
          {/each}
        </div>
        <textarea
          bind:this={textareaEl}
          class="code-input mono"
          wrap="off"
          spellcheck="false"
          value={fileContent}
          placeholder="Select a file from the left explorer to view or edit..."
          onscroll={syncScroll}
          onkeydown={handleEditorKeydown}
          oninput={(e) => onContentChange((e.currentTarget as HTMLTextAreaElement).value)}
        ></textarea>
      </div>
    {:else}
      <div class="diff-view">
        {#if pendingPatches.length === 0}
          <p class="empty">No pending proposed patches to diff.</p>
        {:else}
          <div class="patch-tabs">
            {#each pendingPatches as p, idx (p.path)}
              <button
                class="mono"
                class:tab-active={idx === selectedPatchIdx}
                onclick={() => (selectedPatchIdx = idx)}
              >
                {p.path}
              </button>
            {/each}
          </div>
          {#if loadingDiff}
            <p class="empty">Computing unified diff...</p>
          {:else if activeDiff}
            <div class="diff-meta-bar mono">
              <span>{activeDiff.exists ? 'Modified file' : 'New file'}</span>
              <span class="add-count">+{activeDiff.additions}</span>
              <span class="del-count">-{activeDiff.deletions}</span>
            </div>
            <pre class="diff-pre mono">{#each (activeDiff.diff || '(no textual changes)').split('\n') as line}<div class="diff-line {diffLineClass(line)}">{line}</div>{/each}</pre>
          {/if}
        {/if}
      </div>
    {/if}
  </section>
</div>

<style>
  .coding-layout {
    height: 100%;
    display: grid;
    grid-template-columns: 220px 1fr;
    min-height: 0;
  }
  .file-tree {
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
  .tree-scroll {
    flex: 1;
    overflow-y: auto;
    padding: 0.4rem;
    display: flex;
    flex-direction: column;
    gap: 0.1rem;
  }
  .tree-dir {
    display: flex;
    align-items: center;
    gap: 0.35rem;
    color: var(--muted);
    font-size: 0.78rem;
    padding: 0.25rem 0.4rem;
  }
  .tree-file {
    width: 100%;
    justify-content: flex-start;
    border: none;
    background: transparent;
    padding: 0.28rem 0.4rem;
    border-radius: 5px;
    font-size: 0.78rem;
    text-align: left;
  }
  .tree-file.active {
    background: var(--accent-soft);
    color: var(--accent);
  }
  .truncate {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .editor-col {
    display: flex;
    flex-direction: column;
    min-width: 0;
    min-height: 0;
    background: var(--surface-lowest);
  }
  .editor-bar {
    height: 40px;
    padding: 0 0.75rem;
    border-bottom: 1px solid var(--border);
    background: var(--surface);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
  }
  .file-title {
    display: flex;
    align-items: center;
    gap: 0.4rem;
    font-size: 0.8rem;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .dirty-dot {
    color: var(--accent);
  }
  .editor-actions {
    display: flex;
    align-items: center;
    gap: 0.35rem;
  }
  .tab-active {
    border-color: var(--accent);
    color: var(--accent);
  }
  .approval-banner {
    padding: 0.55rem 0.8rem;
    background: var(--warning-soft);
    border-bottom: 1px solid var(--warning);
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 0.75rem;
    flex-wrap: wrap;
  }
  .approval-banner > div:first-child {
    display: flex;
    flex-direction: column;
    gap: 0.1rem;
  }
  .banner-btns {
    display: flex;
    gap: 0.4rem;
  }
  .editor-surface {
    flex: 1;
    display: flex;
    min-height: 0;
    overflow: hidden;
  }
  .gutter {
    width: 48px;
    padding: 0.75rem 0.5rem 0.75rem 0;
    text-align: right;
    color: var(--muted);
    background: var(--surface);
    border-right: 1px solid var(--border);
    overflow: hidden;
    font-size: 0.78rem;
    line-height: 1.55;
    user-select: none;
  }
  .code-input {
    flex: 1;
    border: none;
    border-radius: 0;
    resize: none;
    padding: 0.75rem;
    font-size: 0.8rem;
    line-height: 1.55;
    background: var(--surface-lowest);
    tab-size: 4;
    white-space: pre;
    overflow-x: auto;
  }
  .diff-view {
    flex: 1;
    display: flex;
    flex-direction: column;
    min-height: 0;
    overflow: hidden;
  }
  .patch-tabs {
    display: flex;
    gap: 0.35rem;
    padding: 0.5rem 0.75rem;
    border-bottom: 1px solid var(--border);
    overflow-x: auto;
  }
  .diff-meta-bar {
    display: flex;
    gap: 0.8rem;
    padding: 0.38rem 0.75rem;
    font-size: 0.76rem;
    border-bottom: 1px solid var(--border);
    background: var(--surface);
  }
  .add-count {
    color: var(--success);
    font-weight: 600;
  }
  .del-count {
    color: var(--danger);
    font-weight: 600;
  }
  .diff-pre {
    flex: 1;
    margin: 0;
    padding: 0.6rem 0;
    overflow: auto;
    font-size: 0.78rem;
    line-height: 1.5;
  }
  .diff-line {
    padding: 0 0.85rem;
    white-space: pre;
    min-width: max-content;
  }
  .diff-add {
    background: var(--success-soft);
    color: var(--success);
  }
  .diff-del {
    background: var(--danger-soft);
    color: var(--danger);
  }
  .diff-hunk {
    background: var(--info-soft);
    color: var(--info);
  }
  .diff-meta {
    color: var(--muted);
    font-weight: 600;
  }
</style>
