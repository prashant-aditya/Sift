import { useState } from 'react'
import { formatCost, formatInt, formatMs, previewValue } from '../lib/format.ts'
import type { AttemptView, LlmCallView, MessageView } from './llmPayload.ts'

export function CutBadge({ chars }: { chars: number }) {
  if (!chars) return null
  return (
    <span className="chip chip-warn" title="Cut at TRACE_MAX_FIELD_CHARS: the call itself had the whole text">
      {formatInt(chars)} cut chars
    </span>
  )
}

function Message({ message, defaultOpen }: { message: MessageView; defaultOpen: boolean }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className="message">
      <div className="message-head">
        <span>
          <b>{message.role}</b> · {formatInt(message.chars)} chars <CutBadge chars={message.cut} />
        </span>
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
          {open ? 'Hide' : 'Show'}
        </button>
      </div>
      {open ? <pre className="pre tall">{message.content}</pre> : null}
    </div>
  )
}

function Params({ params }: { params: Record<string, unknown> }) {
  const entries = Object.entries(params)
  if (!entries.length) return null
  return (
    <div className="run-sub" style={{ marginTop: 0 }}>
      {entries.map(([k, v]) => (
        <span key={k} className="chip">
          {k} <b>{previewValue(v, 40)}</b>
        </span>
      ))}
    </div>
  )
}

function Attempt({ attempt, only }: { attempt: AttemptView; only: boolean }) {
  return (
    <div className={`attempt${attempt.failed ? ' failed' : ''}`}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
        <b>{only ? 'Answer' : `Attempt ${attempt.attempt}`}</b>
        <span className="muted num" style={{ fontSize: 12.5 }}>
          {attempt.source} · {formatMs(attempt.durationMs)}
          {attempt.inputTokens !== null ? ` · ${formatInt(attempt.inputTokens)} in` : ''}
          {attempt.outputTokens !== null ? ` · ${formatInt(attempt.outputTokens)} out` : ''}
          {attempt.finishReason ? ` · ${attempt.finishReason}` : ''}
          {attempt.model ? ` · ${attempt.model}` : ''}
        </span>
      </div>
      <Params params={attempt.params} />
      {attempt.usageUnknown ? (
        <p className="chip chip-warn" style={{ margin: '6px 0' }}>
          The stream reported no token counts
        </p>
      ) : null}
      {attempt.apiError ? (
        <div className="error-box" style={{ margin: '6px 0' }}>
          <b>API error</b> <span className="mono">{attempt.apiError}</span>
        </div>
      ) : null}
      {attempt.validationError ? (
        <div className="error-box" style={{ margin: '6px 0' }}>
          <b>Validation failed</b> <span className="mono">{attempt.validationError}</span>
        </div>
      ) : null}
      {attempt.rawOutput !== null ? (
        <>
          <div style={{ margin: '8px 0 4px' }}>
            <CutBadge chars={attempt.rawOutputCut} />
          </div>
          <pre className="pre tall">{attempt.rawOutput || '(empty answer)'}</pre>
        </>
      ) : null}
      {attempt.reaskMessages.length ? (
        <details className="json" style={{ marginTop: 8 }}>
          <summary>{attempt.reaskMessages.length} messages added to re-ask</summary>
          {attempt.reaskMessages.map((m, i) => (
            <Message key={i} message={m} defaultOpen={false} />
          ))}
        </details>
      ) : null}
    </div>
  )
}

export function LlmCallPanel({ view }: { view: LlmCallView }) {
  const lastMessage = view.messages.length - 1
  return (
    <div>
      <div className="section-title">Call</div>
      <div className="tiles">
        <div className="tile">
          <span>Cost</span>
          <b>{view.priced ? formatCost(view.cost ?? 0) : 'no price'}</b>
        </div>
        <div className="tile">
          <span>Took</span>
          <b>{formatMs(view.elapsedMs)}</b>
        </div>
        <div className="tile">
          <span>Input tokens</span>
          <b>{formatInt(view.inputTokens)}</b>
        </div>
        <div className="tile">
          <span>Output tokens</span>
          <b>{formatInt(view.outputTokens)}</b>
        </div>
        {view.cachedInputTokens ? (
          <div className="tile">
            <span>Cached input</span>
            <b>{formatInt(view.cachedInputTokens)}</b>
          </div>
        ) : null}
        {view.reasoningTokens ? (
          <div className="tile">
            <span>Reasoning</span>
            <b>{formatInt(view.reasoningTokens)}</b>
          </div>
        ) : null}
      </div>
      <dl className="kv" style={{ marginTop: 12 }}>
        <dt>Model</dt>
        <dd>
          <span className="mono">
            {view.provider ? `${view.provider} / ` : ''}
            {view.model ?? '?'}
          </span>
          {view.modelReported && view.modelReported !== view.model ? (
            <span className="muted"> · answered by {view.modelReported}</span>
          ) : null}
        </dd>
        {view.role ? (
          <>
            <dt>Role</dt>
            <dd>{view.role}</dd>
          </>
        ) : null}
        {Object.entries(view.settings).map(([k, v]) => (
          <div key={k} style={{ display: 'contents' }}>
            <dt>{k}</dt>
            <dd className="mono">{previewValue(v, 200)}</dd>
          </div>
        ))}
        {view.finishReason ? (
          <>
            <dt>Finish</dt>
            <dd>{view.finishReason}</dd>
          </>
        ) : null}
        <dt>Attempts</dt>
        <dd>
          {view.attemptCount}
          {view.validationFailures ? ` · ${view.validationFailures} failed validation` : ''}
        </dd>
        {view.responseModel ? (
          <>
            <dt>Response model</dt>
            <dd className="mono">{view.responseModel}</dd>
          </>
        ) : null}
      </dl>

      <div className="section-title">Prompt · {view.messages.length} messages</div>
      {view.messages.length ? (
        view.messages.map((m, i) => <Message key={i} message={m} defaultOpen={i === lastMessage} />)
      ) : (
        <p className="muted">No messages captured (capture level, or the call did not pass them).</p>
      )}

      <div className="section-title">{view.attempts.length > 1 ? `Attempts · ${view.attempts.length}` : 'Answer'}</div>
      {view.attempts.length ? (
        view.attempts.map((a) => <Attempt key={a.attempt} attempt={a} only={view.attempts.length === 1} />)
      ) : (
        <p className="muted">No attempt recorded.</p>
      )}

      {view.result !== undefined ? (
        <>
          <div className="section-title">Parsed result</div>
          <pre className="pre">{JSON.stringify(view.result, null, 2)}</pre>
        </>
      ) : null}
      {view.rawResponse !== undefined ? (
        <details className="json" style={{ marginTop: 12 }}>
          <summary>Raw provider response</summary>
          <pre className="pre">{JSON.stringify(view.rawResponse, null, 2)}</pre>
        </details>
      ) : null}
    </div>
  )
}
