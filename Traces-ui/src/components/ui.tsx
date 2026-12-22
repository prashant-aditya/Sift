import { useState, type ReactNode } from 'react'
import type { Chip as ChipData } from '../config/services.ts'

type IconName =
  | 'check'
  | 'x'
  | 'alert'
  | 'info'
  | 'chevron'
  | 'copy'
  | 'download'
  | 'sun'
  | 'moon'
  | 'monitor'
  | 'refresh'
  | 'skip'
  | 'arrow-left'
  | 'external'

const PATHS: Record<IconName, ReactNode> = {
  check: <path d="M3.5 8.5l3 3 6-7" />,
  x: <path d="M4.5 4.5l7 7m0-7l-7 7" />,
  alert: (
    <>
      <path d="M8 2.2L14.2 13H1.8z" />
      <path d="M8 6.5v3M8 11.3v.2" />
    </>
  ),
  info: (
    <>
      <circle cx="8" cy="8" r="6" />
      <path d="M8 7.2V11M8 5v.2" />
    </>
  ),
  chevron: <path d="M4 6l4 4 4-4" />,
  copy: (
    <>
      <rect x="5.5" y="5.5" width="8" height="8" rx="1.5" />
      <path d="M10.5 3.5v-.5A1.5 1.5 0 009 1.5H3A1.5 1.5 0 001.5 3v6A1.5 1.5 0 003 10.5h.5" />
    </>
  ),
  download: <path d="M8 2v8m-3.5-3.5L8 10l3.5-3.5M2.5 13.5h11" />,
  sun: (
    <>
      <circle cx="8" cy="8" r="3" />
      <path d="M8 1v1.5M8 13.5V15M1 8h1.5M13.5 8H15M3 3l1 1M12 12l1 1M3 13l1-1M12 4l1-1" />
    </>
  ),
  moon: <path d="M13.5 9.5A5.5 5.5 0 016.5 2.5a5.5 5.5 0 107 7z" />,
  monitor: (
    <>
      <rect x="1.5" y="2.5" width="13" height="9" rx="1.5" />
      <path d="M5.5 14h5M8 11.5V14" />
    </>
  ),
  refresh: <path d="M13.5 8A5.5 5.5 0 113 4.8M3 1.8v3h3" />,
  skip: <path d="M4 4l4 4-4 4M9.5 4v8" />,
  'arrow-left': <path d="M13 8H3m4-4L3 8l4 4" />,
  external: <path d="M6.5 3H3v10h10V9.5M9 2h5v5M14 2L7.5 8.5" />,
}

export function Icon({ name, className, title }: { name: IconName; className?: string; title?: string }) {
  return (
    <svg
      className={className}
      width="16"
      height="16"
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden={title ? undefined : true}
      role={title ? 'img' : undefined}
    >
      {title ? <title>{title}</title> : null}
      {PATHS[name]}
    </svg>
  )
}

export function StatusBadge({ status, label }: { status: string; label?: string }) {
  const icon: IconName = status === 'error' ? 'alert' : status === 'skipped' ? 'skip' : 'check'
  return (
    <span className={`status status-${status === 'error' || status === 'skipped' ? status : 'ok'}`}>
      <Icon name={icon} className="status-icon" />
      {label ?? status}
    </span>
  )
}

export function Chip({ chip }: { chip: ChipData }) {
  return (
    <span className="chip" title={chip.title ?? `${chip.label}: ${chip.value}`}>
      {chip.label} <b>{chip.value}</b>
    </span>
  )
}

export function Spinner({ label = 'Loading' }: { label?: string }) {
  return <span className="spinner" role="status" aria-label={label} />
}

export function Notice({
  tone = 'info',
  title,
  children,
  action,
}: {
  tone?: 'info' | 'warn' | 'error'
  title: string
  children?: ReactNode
  action?: ReactNode
}) {
  return (
    <div className={`notice notice-${tone}`} role={tone === 'error' ? 'alert' : undefined}>
      <Icon name={tone === 'info' ? 'info' : 'alert'} className="insight-icon" />
      <div style={{ flex: 1, minWidth: 0 }}>
        <div className="insight-title">{title}</div>
        {children ? <div className="insight-detail">{children}</div> : null}
      </div>
      {action}
    </div>
  )
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>
}

export function CopyButton({ text, label = 'Copy' }: { text: string; label?: string }) {
  const [done, setDone] = useState(false)
  return (
    <button
      type="button"
      className="btn btn-ghost btn-sm"
      onClick={() => {
        void navigator.clipboard?.writeText(text).then(() => {
          setDone(true)
          setTimeout(() => setDone(false), 1200)
        })
      }}
      title={`Copy ${text}`}
    >
      <Icon name={done ? 'check' : 'copy'} />
      {done ? 'Copied' : label}
    </button>
  )
}

/** A floating readout that follows the pointer (charts). */
export interface TooltipState {
  x: number
  y: number
  title: string
  rows: { color?: string; value: string; label: string }[]
}

export function Tooltip({ state }: { state: TooltipState | null }) {
  if (!state) return null
  const left = Math.min(state.x + 14, (typeof window !== 'undefined' ? window.innerWidth : 1200) - 330)
  return (
    <div className="tooltip" style={{ left, top: state.y + 14 }} role="status">
      <div className="tooltip-title">{state.title}</div>
      {state.rows.map((row, i) => (
        <div className="tooltip-row" key={i}>
          {row.color ? <span className="keyline" style={{ background: row.color }} /> : null}
          <b>{row.value}</b>
          <span>{row.label}</span>
        </div>
      ))}
    </div>
  )
}
