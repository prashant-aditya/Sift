import { useEffect } from 'react'
import { ApiError } from '../api/client.ts'
import { useApp } from '../auth/context.ts'
import { Notice } from './ui.tsx'

export function errorText(err: unknown): string {
  if (err instanceof Error) return err.message
  return 'Something went wrong'
}

/** Shows a failed request; a 401 sends the viewer back to sign-in. */
export function ErrorNotice({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const { svc, onUnauthorized } = useApp()
  const unauthorized = error instanceof ApiError && error.kind === 'unauthorized'
  useEffect(() => {
    if (unauthorized) onUnauthorized((error as ApiError).message)
  }, [unauthorized, error, onUnauthorized])
  if (unauthorized) return null
  const title =
    error instanceof ApiError && error.kind === 'forbidden'
      ? `${svc.label} did not accept this login`
      : error instanceof ApiError && error.kind === 'not_found'
        ? 'Not found'
        : `Could not load from ${svc.label}`
  return (
    <Notice
      tone="error"
      title={title}
      action={
        onRetry ? (
          <button type="button" className="btn btn-sm" onClick={onRetry}>
            Retry
          </button>
        ) : undefined
      }
    >
      {errorText(error)}
    </Notice>
  )
}
