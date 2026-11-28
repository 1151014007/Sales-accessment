import { useCallback, useEffect, useRef, useState } from 'react'
import { BookMarked, MessageCircleQuestion, Plus, SearchX, Send } from 'lucide-react'
import { ApiError, get, post } from '../lib/http.ts'
import { Badge } from '../components/ui.tsx'

type Session = { id: string; title: string; last_message_at: string | null }
type Citation = {
  id: string; question: string; answer: string
  source_label: string; source_locator: string; version: number
}
type WebCitation = { title: string; url: string; snippet: string; retrieved_at: string; published_at: string | null }
type Message = {
  id: string; role: 'user' | 'assistant'; content: string; status: string
  answer_mode: string | null; citations: Citation[]; web_status: string
  web_citations: WebCitation[]; retrieval_mode: string; gap_flagged: boolean
}
type Capabilities = { web_search: { configured: boolean; enabled: boolean } }

const MODE_LABEL: Record<string, { text: string; tone: string }> = {
  internal_case: { text: '内部案例', tone: 'green' },
  related_case: { text: '相关案例（条件不同）', tone: 'blue' },
  no_case: { text: '无内部案例', tone: 'amber' },
}

export default function AssistantPage() {
  const [sessions, setSessions] = useState<Session[]>([])
  const [activeId, setActiveId] = useState<string | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState('')
  const [error, setError] = useState('')
  const [sending, setSending] = useState(false)
  const [caps, setCaps] = useState<Capabilities | null>(null)
  const bottomRef = useRef<HTMLDivElement>(null)
  const pollRef = useRef<number | null>(null)

  const loadSessions = useCallback(async () => {
    const data = await get<{ items: Session[] }>('/chat/sessions')
    setSessions(data.items)
    return data.items
  }, [])

  const loadMessages = useCallback(async (sessionId: string) => {
    const data = await get<{ items: Message[] }>(`/chat/sessions/${sessionId}/messages?page_size=200`)
    setMessages(data.items)
    return data.items
  }, [])

  useEffect(() => {
    get<Capabilities>('/settings/capabilities').then(setCaps).catch(() => setCaps(null))
    loadSessions().then(async items => {
      if (items.length > 0) {
        setActiveId(items[0].id)
      } else {
        // 首次使用自动创建一个私有会话
        try {
          const session = await post<Session>('/chat/sessions', {})
          await loadSessions()
          setActiveId(session.id)
        } catch { /* 创建失败时保持空态 */ }
      }
    }).catch(e => setError(e instanceof ApiError ? e.message : '加载失败'))
  }, [loadSessions])

  useEffect(() => {
    if (activeId) {
      loadMessages(activeId).catch(e => setError(e instanceof ApiError ? e.message : '加载失败'))
    }
  }, [activeId, loadMessages])

  useEffect(() => {
    // jsdom 环境无 scrollIntoView；浏览器中滚动到底部
    bottomRef.current?.scrollIntoView?.({ block: 'end' })
  }, [messages])

  // 轮询 pending/needs_check 的助手消息（真实任务状态，不假装成功）
  useEffect(() => {
    const pending = messages.filter(m => m.role === 'assistant' && m.status === 'pending')
    if (pending.length === 0 || !activeId) return
    pollRef.current = window.setInterval(async () => {
      try {
        const updated = await loadMessages(activeId)
        if (!updated.some(m => m.role === 'assistant' && m.status === 'pending')) {
          if (pollRef.current) window.clearInterval(pollRef.current)
        }
      } catch { /* 轮询失败静默，下轮重试 */ }
    }, 1500)
    return () => { if (pollRef.current) window.clearInterval(pollRef.current) }
  }, [messages, activeId, loadMessages])

  const newSession = async () => {
    try {
      const session = await post<Session>('/chat/sessions', {})
      await loadSessions()
      setActiveId(session.id)
      setMessages([])
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '创建会话失败')
    }
  }

  const send = async () => {
    if (!activeId || !input.trim() || sending) return
    setSending(true); setError('')
    try {
      await post(`/chat/sessions/${activeId}/messages`, {
        content: input.trim(), client_message_id: crypto.randomUUID(),
      })
      setInput('')
      await loadMessages(activeId)
      await loadSessions()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '发送失败')
    } finally {
      setSending(false)
    }
  }

  const flagGap = async (messageId: string) => {
    try {
      await post(`/chat/messages/${messageId}/flag-gap`)
      if (activeId) await loadMessages(activeId)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '标记失败')
    }
  }

  const searchMissing = caps && (!caps.web_search.enabled || !caps.web_search.configured)

  return (
    <div className="page" style={{ display: 'flex', gap: 16, alignItems: 'stretch' }}>
      <aside className="card" style={{ width: 220, flex: 'none', display: 'flex', flexDirection: 'column' }}>
        <div className="row" style={{ padding: 10, borderBottom: '1px solid var(--border)' }}>
          <strong style={{ fontSize: 13 }}>我的会话</strong>
          <div className="spacer" />
          <button className="btn sm" onClick={() => void newSession()} aria-label="新建会话"><Plus size={12} /></button>
        </div>
        <div style={{ flex: 1, overflowY: 'auto' }}>
          {sessions.length === 0 && <div className="empty small">暂无会话</div>}
          {sessions.map(s => (
            <button key={s.id} className={`nav-item${s.id === activeId ? ' active' : ''}`}
                    style={{ borderRadius: 0 }} onClick={() => setActiveId(s.id)}>
              <MessageCircleQuestion size={14} />
              <span className="nav-label" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {s.title || '新会话'}
              </span>
            </button>
          ))}
        </div>
      </aside>

      <section style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
        <div className="row" style={{ marginBottom: 10 }}>
          <h1 style={{ fontSize: 16 }}>销售助手</h1>
          <Badge tone="accent">私有会话 · 优先内部资料</Badge>
          {searchMissing && (
            <span className="row small muted"><SearchX size={13} /> 联网搜索未配置：无内部案例时仅给有限建议</span>
          )}
        </div>
        {error && <div className="alert error" role="alert">{error}</div>}

        <div className="card" style={{ flex: 1, minHeight: 320, overflowY: 'auto', padding: 14 }}>
          {!activeId && <div className="empty">选择或新建一个会话开始提问</div>}
          {messages.map(m => (
            <MessageBubble key={m.id} message={m} onFlag={() => void flagGap(m.id)} />
          ))}
          <div ref={bottomRef} />
        </div>

        <div className="row" style={{ marginTop: 10, gap: 8 }}>
          <textarea className="textarea" rows={2} placeholder="描述销售场景或顾客问题…（每次先检索内部资料）"
                    value={input} maxLength={4000}
                    onChange={e => setInput(e.target.value)}
                    onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void send() } }} />
          <button className="btn primary" disabled={sending || !input.trim() || !activeId}
                  onClick={() => void send()}>
            <Send size={14} /> 发送
          </button>
        </div>
      </section>
    </div>
  )
}

function MessageBubble({ message, onFlag }: { message: Message; onFlag: () => void }) {
  const [showCites, setShowCites] = useState(false)
  const isUser = message.role === 'user'
  const mode = message.answer_mode ? MODE_LABEL[message.answer_mode] : null
  return (
    <div style={{ display: 'flex', justifyContent: isUser ? 'flex-end' : 'flex-start', marginBottom: 12 }}>
      <div style={{ maxWidth: '82%' }}>
        <div className="card card-pad"
             style={{ background: isUser ? 'var(--accent-soft)' : 'var(--bg)', borderColor: isUser ? 'transparent' : 'var(--border)' }}>
          {isUser
            ? <div style={{ whiteSpace: 'pre-wrap' }}>{message.content}</div>
            : (
              <div>
                {message.status === 'pending' && (
                  <span className="muted small">正在检索内部资料并生成回答…（真实任务状态轮询）</span>
                )}
                {message.status === 'needs_check' && (
                  <div className="alert warn" style={{ marginBottom: 6 }}>
                    模型结果未知，待管理员核对；系统不会自动重发付费请求。
                  </div>
                )}
                {message.status === 'failed' && (
                  <div className="alert error" style={{ marginBottom: 6 }}>{message.content || '生成失败'}</div>
                )}
                {message.status === 'done' && (
                  <>
                    <div className="row" style={{ marginBottom: 6 }}>
                      {mode && <Badge tone={mode.tone}>{mode.text}</Badge>}
                      {message.retrieval_mode && (
                        <Badge>{message.retrieval_mode === 'vector' ? '语义检索' : '关键词检索'}</Badge>
                      )}
                      {message.web_status === 'ok' && <Badge tone="blue">已联网参考</Badge>}
                      {message.web_status === 'not_configured' && <Badge tone="amber">联网搜索未配置</Badge>}
                      {message.web_status === 'failed' && <Badge tone="red">联网搜索失败</Badge>}
                      {message.web_status === 'no_results' && <Badge>联网无结果</Badge>}
                      {message.gap_flagged && <Badge tone="green">已标记待补案例</Badge>}
                    </div>
                    <div style={{ whiteSpace: 'pre-wrap' }}>{message.content}</div>
                    {message.citations.length > 0 && (
                      <div style={{ marginTop: 8 }}>
                        <button className="btn sm ghost" onClick={() => setShowCites(v => !v)}>
                          <BookMarked size={12} /> {showCites ? '收起' : '查看'}内部依据（{message.citations.length}）
                        </button>
                        {showCites && (
                          <div className="stack" style={{ marginTop: 6, gap: 6 }}>
                            {message.citations.map(c => (
                              <div className="card card-pad" key={c.id} style={{ background: 'var(--bg-subtle)' }}>
                                <div className="small"><strong>{c.question}</strong></div>
                                <div className="small muted">{c.answer}</div>
                                <div className="row small muted" style={{ marginTop: 4 }}>
                                  <span className="mono">来源: {c.source_locator}</span>
                                  <span>v{c.version}</span>
                                  <span>{c.source_label}</span>
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                    {message.web_citations.length > 0 && (
                      <div style={{ marginTop: 8 }}>
                        <div className="small muted" style={{ marginBottom: 4 }}>外部资料（仅辅助建议，不代表公司结论）：</div>
                        {message.web_citations.map((w, i) => (
                          <div className="small" key={i}>
                            <a href={w.url} target="_blank" rel="noreferrer">{w.title || w.url}</a>
                            <span className="muted"> · 检索时间 {new Date(w.retrieved_at).toLocaleString('zh-CN')}</span>
                            {w.published_at && <span className="muted"> · 发布 {w.published_at}</span>}
                          </div>
                        ))}
                      </div>
                    )}
                    <div className="row" style={{ marginTop: 8 }}>
                      <button className="btn sm" onClick={onFlag} disabled={message.gap_flagged}>
                        {message.gap_flagged ? '已标记待补充' : '标记待补案例'}
                      </button>
                      <span className="small muted">标记后由管理员人工整理，才会进入资料库</span>
                    </div>
                  </>
                )}
              </div>
            )}
        </div>
      </div>
    </div>
  )
}
