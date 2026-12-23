<script lang="ts">
  export interface ToastItem {
    id: number;
    kind: 'info' | 'success' | 'error';
    message: string;
  }

  interface Props {
    toasts: ToastItem[];
    onDismiss: (id: number) => void;
  }

  let { toasts, onDismiss }: Props = $props();
</script>

<div class="toast-stack" aria-live="polite">
  {#each toasts as t (t.id)}
    <div class="toast {t.kind}" role={t.kind === 'error' ? 'alert' : 'status'} aria-live={t.kind === 'error' ? 'assertive' : 'polite'}>
      <span>{t.message}</span>
      <button class="ghost icon-btn" onclick={() => onDismiss(t.id)} aria-label="Dismiss">×</button>
    </div>
  {/each}
</div>

<style>
  .toast-stack {
    position: fixed;
    right: 1rem;
    bottom: 2.6rem;
    z-index: 120;
    display: flex;
    flex-direction: column;
    gap: 0.45rem;
    max-width: min(380px, 90vw);
  }
  .toast {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.65rem;
    padding: 0.55rem 0.7rem;
    border-radius: 8px;
    background: var(--surface-lowest);
    border: 1px solid var(--border);
    box-shadow: 0 10px 28px rgba(0, 0, 0, 0.25);
    font-size: 0.82rem;
  }
  .toast.success {
    border-color: var(--success);
  }
  .toast.error {
    border-color: var(--danger);
    color: var(--danger);
  }
</style>
