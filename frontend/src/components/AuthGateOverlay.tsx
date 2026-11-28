import { Loader2, Lock } from 'lucide-react'
import { useState } from 'react'
import { api } from '../api/client'

interface AuthGateOverlayProps {
  open: boolean
  onUnlocked: () => void
}

export function AuthGateOverlay({ open, onUnlocked }: AuthGateOverlayProps) {
  const [token, setToken] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (!open) return null

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    const cleaned = token.trim()
    if (!cleaned || submitting) return
    setSubmitting(true)
    setError(null)
    try {
      await api.login(cleaned)
      setToken('')
      onUnlocked()
    } catch (err) {
      setError(err instanceof Error ? err.message : '口令校验失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-50/95 dark:bg-stone-950/95 backdrop-blur-sm p-4">
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="w-full max-w-sm rounded-2xl border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 p-6 shadow-xl space-y-4"
      >
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-stone-900 dark:bg-stone-100 text-white dark:text-stone-900 shrink-0">
            <Lock className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-base font-semibold text-stone-900 dark:text-stone-100">
              AnkiLoom 访问验证
            </h1>
            <p className="text-xs text-stone-500 dark:text-stone-400">
              已启用云端安全门禁，请输入访问口令解锁工作台
            </p>
          </div>
        </div>

        <div className="space-y-2">
          <input
            type="password"
            autoFocus
            autoComplete="current-password"
            value={token}
            onChange={(e) => setToken(e.target.value)}
            placeholder="输入 ANKILOOM_API_TOKEN..."
            className="w-full rounded-lg border border-stone-200 dark:border-stone-700 bg-stone-50 dark:bg-stone-950 px-3 py-2.5 text-sm text-stone-900 dark:text-stone-100 placeholder:text-stone-400 focus:border-stone-500 focus:bg-white dark:focus:bg-stone-900 focus:outline-none"
          />
          {error && <p className="text-xs text-red-600 dark:text-red-400">{error}</p>}
        </div>

        <button
          type="submit"
          disabled={!token.trim() || submitting}
          className="w-full inline-flex items-center justify-center gap-2 rounded-lg bg-stone-900 dark:bg-stone-100 px-4 py-2.5 text-sm font-medium text-white dark:text-stone-900 hover:bg-stone-800 dark:hover:bg-white disabled:opacity-50 transition cursor-pointer"
        >
          {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
          {submitting ? '验证中...' : '解锁工作台'}
        </button>
      </form>
    </div>
  )
}
