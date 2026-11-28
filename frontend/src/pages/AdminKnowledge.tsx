import { useCallback, useEffect, useRef, useState } from 'react'
import { Database, FileUp, RefreshCw, Search } from 'lucide-react'
import { ApiError, get, patch, post } from '../lib/http.ts'
import { Badge, Dialog, Empty } from '../components/ui.tsx'
import AdminBanks from './AdminBanks.tsx'

type Batch = {
  id: string; file_name: string; file_hash: string; status: string
  total_rows: number; valid_rows: number; item_count: number
  invalid_rows: { row: number; reason: string }[]
  sample: Record<string, unknown>[]
  created_at: string | null; committed_at: string | null
}

type Item = {
  id: string; question: string; answer: string; category: string; tags: string[]
  status: string; version: number; source_label: string; source_locator: string
  source_ref: string; embedding_status: string; row_number: number
}

type Capabilities = {
  cloud_enabled: boolean
  embedding: { model: string; configured: boolean }
  web_search: { configured: boolean; enabled: boolean }
}

const EMBED_LABEL: Record<string, { text: string; tone: string }> = {
  done: { text: '已向量索引', tone: 'green' },
  pending: { text: '待索引', tone: 'amber' },
  queued: { text: '索引排队中', tone: 'amber' },
  failed: { text: '索引失败(保留旧向量)', tone: 'red' },
  keyword: { text: '关键词降级', tone: 'blue' },
}

export default function AdminKnowledgePage() {
  const [tab, setTab] = useState<'materials' | 'banks' | 'gaps'>('materials')
  const [caps, setCaps] = useState<Capabilities | null>(null)
  const [batches, setBatches] = useState<Batch[]>([])
  const [preview, setPreview] = useState<Batch | null>(null)
  const [items, setItems] = useState<Item[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [keyword, setKeyword] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [editItem, setEditItem] = useState<Item | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  const loadBatches = useCallback(async () => {
    const data = await get<{ items: Batch[] }>('/admin/imports')
    setBatches(data.items)
  }, [])

  const loadItems = useCallback(async (p = page, kw = keyword, st = statusFilter) => {
    const params = new URLSearchParams({ page: String(p), page_size: '20' })
    if (kw) params.set('keyword', kw)
    if (st) params.set('status', st)
    const data = await get<{ items: Item[]; total: number }>(`/admin/knowledge?${params}`)
    setItems(data.items)
    setTotal(data.total)
  }, [page, keyword, statusFilter])

  useEffect(() => {
    get<Capabilities>('/settings/capabilities').then(setCaps).catch(() => setCaps(null))
    loadBatches().catch(e => setError(e instanceof ApiError ? e.message : '加载失败'))
  }, [loadBatches])

  useEffect(() => {
    loadItems().catch(e => setError(e instanceof ApiError ? e.message : '加载失败'))
  }, [loadItems])

  const upload = async (file: File) => {
    setError('')
    setBusy(true)
    try {
      const form = new FormData()
      form.append('file', file)
      const batch = await api_upload(form)
      setPreview(batch)
      await loadBatches()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '上传失败')
    } finally {
      setBusy(false)
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  const commit = async (batch: Batch) => {
    setError('')
    setBusy(true)
    try {
      await post(`/admin/imports/${batch.id}/commit`)
      setPreview(null)
      await Promise.all([loadBatches(), loadItems(1)])
      setPage(1)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '提交失败')
    } finally {
      setBusy(false)
    }
  }

  const toggleStatus = async (item: Item) => {
    setError('')
    try {
      await patch(`/admin/knowledge/${item.id}`, {
        status: item.status === 'active' ? 'disabled' : 'active',
        expected_version: item.version,
      })
      await loadItems()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '操作失败')
    }
  }

  const reindex = async () => {
    setError('')
    setNotice('')
    try {
      const result = await post<{ queued: number; job: { id: string } | null }>(
        '/admin/knowledge/reindex', { include_keyword: true })
      if (result.queued === 0) {
        setNotice('没有需要重建索引的资料。')
      } else {
        setNotice(`已入队重建 ${result.queued} 条资料的向量索引（任务 ${result.job?.id.slice(0, 8)}…），由 worker 消费。`)
      }
      await loadItems()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '重建索引失败')
    }
  }

  const embeddingNotice = caps && !caps.cloud_enabled
    ? '云调用未开启：导入资料使用关键词检索降级，开启并配置向量 Key 后由 AI 任务建立 1024 维索引。'
    : caps && !caps.embedding.configured
      ? '向量 Key 未配置：当前为关键词检索降级。'
      : null

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>资料与题库</h1>
          <p>导入数据中台导出的已审核案例（CSV/JSON），确认入库后用于 RAG 检索与出题。</p>
        </div>
        {tab === 'materials' && (
          <div className="row">
            <button className="btn" onClick={() => void reindex()} title="对待索引/失败/降级资料重建向量索引">
              <RefreshCw size={14} /> 重建向量索引
            </button>
            <label className="btn primary" style={{ cursor: busy ? 'wait' : 'pointer' }}>
              <FileUp size={14} /> 上传导入文件
              <input ref={fileRef} type="file" accept=".csv,.json" hidden disabled={busy}
                     onChange={e => { const f = e.target.files?.[0]; if (f) void upload(f) }} />
            </label>
          </div>
        )}
      </div>

      <div className="login-tabs" style={{ maxWidth: 320, marginBottom: 14 }}>
        <button className={tab === 'materials' ? 'on' : ''} onClick={() => setTab('materials')}>资料</button>
        <button className={tab === 'banks' ? 'on' : ''} onClick={() => setTab('banks')}>题库</button>
        <button className={tab === 'gaps' ? 'on' : ''} onClick={() => setTab('gaps')}>待补案例</button>
      </div>

      {tab === 'banks' && <AdminBanks />}
      {tab === 'gaps' && <GapList />}

      {tab === 'materials' && (<>
      {error && <div className="alert error" role="alert">{error}</div>}
      {notice && <div className="alert info">{notice}</div>}
      {embeddingNotice && <div className="alert info">{embeddingNotice}</div>}

      <section className="card" style={{ marginBottom: 16 }}>
        <div className="row" style={{ padding: '10px 12px', borderBottom: '1px solid var(--border)' }}>
          <Database size={15} className="muted" />
          <strong style={{ fontSize: 13 }}>导入批次</strong>
          <div className="spacer" />
          <button className="btn ghost sm" onClick={() => void loadBatches()}><RefreshCw size={12} /> 刷新</button>
        </div>
        {batches.length === 0
          ? <Empty text="尚无导入批次；上传数据中台导出的 CSV 开始。" />
          : (
            <table className="table">
              <thead>
                <tr><th>文件</th><th>状态</th><th>有效行</th><th>入库条目</th><th>时间</th></tr>
              </thead>
              <tbody>
                {batches.map(b => (
                  <tr key={b.id}>
                    <td>
                      <div>{b.file_name}</div>
                      <div className="mono muted">{b.file_hash.slice(0, 12)}…</div>
                    </td>
                    <td>
                      {b.status === 'committed'
                        ? <Badge tone="green">已入库</Badge>
                        : <button className="btn sm primary" disabled={busy || b.valid_rows === 0}
                                  onClick={() => void commit(b)}>确认入库</button>}
                    </td>
                    <td>{b.valid_rows}/{b.total_rows}</td>
                    <td>{b.item_count}</td>
                    <td className="muted small">{b.created_at ? new Date(b.created_at).toLocaleString('zh-CN') : ''}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
      </section>

      <section className="card">
        <div className="row" style={{ padding: '10px 12px', borderBottom: '1px solid var(--border)', gap: 8 }}>
          <strong style={{ fontSize: 13 }}>知识条目</strong>
          <div className="spacer" />
          <div className="row" style={{ gap: 6 }}>
            <input className="input" style={{ width: 200 }} placeholder="搜索问题/答案/主题"
                   value={keyword} onChange={e => setKeyword(e.target.value)}
                   onKeyDown={e => { if (e.key === 'Enter') { setPage(1); void loadItems(1) } }} />
            <select className="select" style={{ width: 110 }} value={statusFilter}
                    onChange={e => { setStatusFilter(e.target.value); setPage(1); void loadItems(1, keyword, e.target.value) }}>
              <option value="">全部状态</option>
              <option value="active">启用</option>
              <option value="disabled">停用</option>
            </select>
            <button className="btn sm" onClick={() => { setPage(1); void loadItems(1) }}><Search size={12} /> 搜索</button>
          </div>
        </div>
        {items.length === 0
          ? <Empty text="暂无资料条目" />
          : items.map(item => {
            const emb = EMBED_LABEL[item.embedding_status] || { text: item.embedding_status, tone: '' }
            return (
              <div className="list-row" key={item.id} style={{ alignItems: 'flex-start' }}>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div style={{ fontWeight: 500 }}>{item.question}</div>
                  <div className="muted small" style={{ whiteSpace: 'pre-wrap' }}>{item.answer}</div>
                  <div className="row small muted" style={{ marginTop: 4, flexWrap: 'wrap' }}>
                    {item.category && <Badge>{item.category}</Badge>}
                    {item.tags.map(t => <Badge key={t} tone="blue">{t}</Badge>)}
                    <Badge tone={emb.tone}>{emb.text}</Badge>
                    <span className="mono" title="来源定位">来源: {item.source_locator}</span>
                    {item.source_ref && <span className="mono">原始来源: {item.source_ref}</span>}
                    <span>v{item.version}</span>
                  </div>
                </div>
                <div className="row">
                  <button className="btn sm" onClick={() => setEditItem(item)}>编辑</button>
                  <button className={`btn sm ${item.status === 'active' ? '' : 'primary'}`}
                          onClick={() => void toggleStatus(item)}>
                    {item.status === 'active' ? '停用' : '启用'}
                  </button>
                </div>
              </div>
            )
          })}
        {total > 20 && (
          <div className="row" style={{ padding: 10, justifyContent: 'center', gap: 8 }}>
            <button className="btn sm" disabled={page <= 1}
                    onClick={() => { setPage(p => p - 1); void loadItems(page - 1) }}>上一页</button>
            <span className="small muted">第 {page} 页 / 共 {Math.ceil(total / 20)} 页（{total} 条）</span>
            <button className="btn sm" disabled={page * 20 >= total}
                    onClick={() => { setPage(p => p + 1); void loadItems(page + 1) }}>下一页</button>
          </div>
        )}
      </section>
      </>)}

      {preview && (
        <Dialog title={`导入预览：${preview.file_name}`} onClose={() => setPreview(null)} wide>
          <div className="row" style={{ marginBottom: 10 }}>
            <Badge tone="green">有效 {preview.valid_rows}</Badge>
            <Badge tone={preview.invalid_rows.length ? 'red' : ''}>问题行 {preview.invalid_rows.length}</Badge>
            <Badge>共 {preview.total_rows} 行</Badge>
            <span className="mono muted small">{preview.file_hash.slice(0, 16)}…</span>
          </div>
          {preview.invalid_rows.length > 0 && (
            <div className="alert warn">
              问题行：{preview.invalid_rows.slice(0, 5).map(r => `第${r.row}行(${r.reason})`).join('；')}
              {preview.invalid_rows.length > 5 ? ' 等' : ''}
            </div>
          )}
          {preview.sample.length > 0 && (
            <table className="table">
              <thead><tr><th>行</th><th>问题</th><th>答案</th><th>主题</th></tr></thead>
              <tbody>
                {preview.sample.map((s, i) => (
                  <tr key={i}>
                    <td>{String(s.row)}</td>
                    <td>{String(s.question).slice(0, 40)}</td>
                    <td>{String(s.answer).slice(0, 60)}</td>
                    <td>{String(s.category || '')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <div className="dialog-actions">
            <button className="btn" onClick={() => setPreview(null)}>取消</button>
            <button className="btn primary" disabled={busy || preview.valid_rows === 0}
                    onClick={() => void commit(preview)}>确认入库</button>
          </div>
        </Dialog>
      )}

      {editItem && (
        <EditDialog item={editItem} onClose={() => setEditItem(null)}
                    onSaved={async () => { setEditItem(null); await loadItems() }} />
      )}
    </div>
  )
}

function EditDialog({ item, onClose, onSaved }: { item: Item; onClose: () => void; onSaved: () => Promise<void> }) {
  const [question, setQuestion] = useState(item.question)
  const [answer, setAnswer] = useState(item.answer)
  const [category, setCategory] = useState(item.category)
  const [tags, setTags] = useState(item.tags.join(','))
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const save = async () => {
    setBusy(true)
    setError('')
    try {
      await patch(`/admin/knowledge/${item.id}`, {
        question, answer, category,
        tags: tags.split(/[,，]/).map(t => t.trim()).filter(Boolean),
        expected_version: item.version,
      })
      await onSaved()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '保存失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog title={`编辑资料（v${item.version}）`} onClose={onClose}>
      {error && <div className="alert error">{error}</div>}
      <div className="field">
        <label htmlFor="eq">问题</label>
        <input id="eq" className="input" value={question} onChange={e => setQuestion(e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor="ea">答案</label>
        <textarea id="ea" className="textarea" value={answer} onChange={e => setAnswer(e.target.value)} />
      </div>
      <div className="grid-2">
        <div className="field">
          <label htmlFor="ec">主题</label>
          <input id="ec" className="input" value={category} onChange={e => setCategory(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="et">标签（逗号分隔）</label>
          <input id="et" className="input" value={tags} onChange={e => setTags(e.target.value)} />
        </div>
      </div>
      <p className="small muted">保存将生成新版本并保留来源；内容变更后向量索引标记为待重建。</p>
      <div className="dialog-actions">
        <button className="btn" onClick={onClose}>取消</button>
        <button className="btn primary" disabled={busy} onClick={() => void save()}>保存</button>
      </div>
    </Dialog>
  )
}

async function api_upload(form: FormData): Promise<Batch> {
  const response = await fetch('/api/v1/admin/imports/preview', {
    method: 'POST', body: form, credentials: 'same-origin',
    headers: { 'X-CSRF-Token': csrfToken() },
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new ApiError(response.status, data.code || 'upload_failed', data.message || '上传失败')
  return data as Batch
}

type GapMessage = {
  id: string; username: string; content: string; answer_mode: string | null
  session_id: string; created_at: string
}

function GapList() {
  const [items, setItems] = useState<GapMessage[]>([])
  const [error, setError] = useState('')

  useEffect(() => {
    get<{ items: GapMessage[] }>('/admin/chat/gaps')
      .then(d => setItems(d.items))
      .catch(e => setError(e instanceof ApiError ? e.message : '加载失败'))
  }, [])

  return (
    <section className="card">
      <div className="row" style={{ padding: '10px 12px', borderBottom: '1px solid var(--border)' }}>
        <strong style={{ fontSize: 13 }}>学员标记的待补充案例</strong>
        <span className="small muted">聊天回复不会自动进入资料库；需人工整理后导入。</span>
      </div>
      {error && <div className="alert error">{error}</div>}
      {items.length === 0
        ? <Empty text="暂无待补案例标记" />
        : items.map(item => (
          <div className="list-row" key={item.id} style={{ alignItems: 'flex-start' }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div className="row small muted">
                <Badge>{item.username}</Badge>
                {item.answer_mode && <Badge tone="amber">{item.answer_mode}</Badge>}
                <span>{new Date(item.created_at).toLocaleString('zh-CN')}</span>
              </div>
              <div className="small" style={{ whiteSpace: 'pre-wrap', marginTop: 4 }}>
                {item.content.slice(0, 400)}
              </div>
            </div>
          </div>
        ))}
    </section>
  )
}

function csrfToken(): string {
  const prefix = 'training_csrf='
  return document.cookie.split(';').map(v => v.trim()).find(v => v.startsWith(prefix))?.slice(prefix.length) || ''
}
