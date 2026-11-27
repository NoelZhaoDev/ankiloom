import { useEffect } from 'react'

export interface HotkeyHandlers {
  disabled?: boolean
  onSelectExample: (index: number) => void
  onReplayPrimary: () => void
  onReplayWord: () => void
  onToggleRawHtml: () => void
  onGenerateExamples: () => void
  onApprove: () => void
  onSkip: () => void
  onEscape?: () => void
  onPrevExamplePage?: () => void
  onNextExamplePage?: () => void
  onPrevProposal?: () => void
  onNextProposal?: () => void
  onToggleQueueRail?: () => void
  onFocusAnkiPreview?: () => void
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName
  return (
    tag === 'INPUT' ||
    tag === 'TEXTAREA' ||
    tag === 'SELECT' ||
    target.isContentEditable
  )
}

/**
 * Spec §6 Full Keyboard-First Controller:
 * - Suppresses single-letter / digit / Space / arrow shortcuts while focus is in an editable input
 * - Cmd/Ctrl + Enter ALWAYS fires globally so users can approve immediately after tweaking definition
 * - Escape always fires before `disabled` guard so drawers/modals close immediately
 */
export function useHotkeys(handlers: HotkeyHandlers): void {
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.isComposing) return

      if (e.key === 'Escape') {
        handlers.onEscape?.()
        return
      }

      if (handlers.disabled) return

      // Global Cmd+Enter / Ctrl+Enter approve shortcut (works inside textarea/input too)
      if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
        e.preventDefault()
        handlers.onApprove()
        return
      }

      // Suppress single-key shortcuts when typing in inputs or holding modifiers
      if (isEditableTarget(e.target) || e.metaKey || e.ctrlKey || e.altKey) {
        return
      }

      if (e.key >= '1' && e.key <= '5') {
        e.preventDefault()
        handlers.onSelectExample(Number(e.key) - 1)
        return
      }

      switch (e.key) {
        case ' ':
          e.preventDefault()
          handlers.onReplayPrimary()
          break
        case 'w':
        case 'W':
          e.preventDefault()
          handlers.onReplayWord()
          break
        case 'r':
        case 'R':
          e.preventDefault()
          handlers.onToggleRawHtml()
          break
        case 'p':
        case 'P':
          e.preventDefault()
          handlers.onFocusAnkiPreview?.()
          break
        case 'q':
        case 'Q':
          e.preventDefault()
          handlers.onToggleQueueRail?.()
          break
        case 'g':
        case 'G':
          e.preventDefault()
          handlers.onGenerateExamples()
          break
        case 'Enter':
          e.preventDefault()
          handlers.onApprove()
          break
        case 's':
        case 'S':
          e.preventDefault()
          handlers.onSkip()
          break
        case '[':
        case 'ArrowLeft':
          e.preventDefault()
          handlers.onPrevExamplePage?.()
          break
        case ']':
        case 'ArrowRight':
          e.preventDefault()
          handlers.onNextExamplePage?.()
          break
        case 'ArrowUp':
          e.preventDefault()
          handlers.onPrevProposal?.()
          break
        case 'ArrowDown':
          e.preventDefault()
          handlers.onNextProposal?.()
          break
      }
    }

    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [handlers])
}
