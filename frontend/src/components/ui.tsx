import { useEffect, useRef, type ReactNode } from 'react'
import { Inbox } from 'lucide-react'

export function Badge({ tone = '', children }: { tone?: string; children: ReactNode }) {
  return <span className={`badge ${tone}`}>{children}</span>
}

export function Empty({ text, children }: { text: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <Inbox />
      <div>{text}</div>
      {children}
    </div>
  )
}

export function Spinner() {
  return <span className="muted small">加载中…</span>
}

export function Dialog({ title, onClose, children, wide }: {
  title: string; onClose: () => void; children: ReactNode; wide?: boolean
}) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    const focusable = ref.current?.querySelector<HTMLElement>('button, input, textarea, select, [tabindex]')
    focusable?.focus()
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  return (
    <div className="dialog-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose() }}>
      <div className="dialog" ref={ref} role="dialog" aria-modal="true" aria-label={title}
           style={wide ? { maxWidth: 720 } : undefined}>
        <h2>{title}</h2>
        {children}
      </div>
    </div>
  )
}

export function Progress({ value, max }: { value: number; max: number }) {
  const pct = max > 0 ? Math.min(100, Math.round((value / max) * 100)) : 0
  return (
    <div className="row" style={{ gap: 10 }}>
      <div className="progress" style={{ flex: 1 }}><div style={{ width: `${pct}%` }} /></div>
      <span className="small muted">{value}/{max}</span>
    </div>
  )
}
