import { useCallback, useEffect, useState } from 'react'
import { Plus, RefreshCw, Wand2 } from 'lucide-react'
import { ApiError, get, post } from '../lib/http.ts'
import { Badge, Dialog, Empty } from '../components/ui.tsx'

type Bank = {
  id: string; number: number; name: string; status: string
  question_count: number; published_at: string | null
}
type Question = {
  id: string; stem: string; options: Record<string, string>; correct_option: string
  explanation: string; category: string; difficulty: string; status: string; version: number
  source_refs: { item_id: string; source_locator: string }[]
}
type KnowledgeLite = { id: string; question: string; source_locator: string; status: string }
type Job = { id: string; state: string; kind: string; error_code: string | null; result: Record<string, number> }

const STATUS_TONE: Record<string, string> = { draft: 'amber', published: 'green', retired: '' }
const STATUS_LABEL: Record<string, string> = { draft: '草稿', published: '已发布', retired: '已停用' }

export default function AdminBanks() {
  const [banks, setBanks] = useState<Bank[]>([])
  const [selected, setSelected] = useState<Bank | null>(null)
  const [detail, setDetail] = useState<{ bank: Bank; questions: Question[] } | null>(null)
  const [knowledge, setKnowledge] = useState<KnowledgeLite[]>([])
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [creating, setCreating] = useState(false)
  const [editing, setEditing] = useState<Question | 'new' | null>(null)
  const [generating, setGenerating] = useState(false)
  const [caps, setCaps] = useState<{ cloud_enabled: boolean } | null>(null)

  const loadBanks = useCallback(async () => {
    const data = await get<{ items: Bank[] }>('/admin/banks')
    setBanks(data.items)
  }, [])

  const loadDetail = useCallback(async (bank: Bank) => {
    const data = await get<{ bank?: Bank } & Bank & { questions: Question[] }>(`/admin/banks/${bank.id}`)
    setDetail({ bank: { ...bank, ...data }, questions: data.questions })
    setSelected(bank)
  }, [])

  useEffect(() => {
    loadBanks().catch(e => setError(e instanceof ApiError ? e.message : '加载失败'))
    get<{ items: KnowledgeLite[]; total: number }>('/admin/knowledge?page_size=100&status=active')
      .then(d => setKnowledge(d.items)).catch(() => setKnowledge([]))
    get<{ cloud_enabled: boolean }>('/settings/capabilities').then(setCaps).catch(() => setCaps(null))
  }, [loadBanks])

  const createBank = async (name: string) => {
    await post('/admin/banks/drafts', { name })
    setCreating(false)
    await loadBanks()
  }

  const publish = async (bank: Bank) => {
    setError(''); setNotice('')
    try {
      const result = await post<Bank>(`/admin/banks/${bank.id}/publish`)
      setNotice(`题库《${result.name}》已发布并冻结（${result.question_count} 题）。`)
      await Promise.all([loadBanks(), loadDetail(bank)])
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '发布失败')
    }
  }

  const retire = async (bank: Bank) => {
    try {
      await post(`/admin/banks/${bank.id}/retire`)
      await Promise.all([loadBanks(), loadDetail(bank)])
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '停用失败')
    }
  }

  const removeQuestion = async (q: Question) => {
    try {
      await api_delete(`/admin/questions/${q.id}`)
      if (selected) await loadDetail(selected)
      await loadBanks()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '删除失败')
    }
  }

  const runGenerate = async (itemIds: string[], count: number, key: string): Promise<Job> => {
    if (!selected) throw new Error('未选择题库')
    return await post<Job>(`/admin/banks/${selected.id}/generate`,
      { knowledge_item_ids: itemIds, count, idempotency_key: key })
  }

  return (
    <div className="stack">
      {error && <div className="alert error" role="alert">{error}</div>}
      {notice && <div className="alert info">{notice}</div>}

      <section className="card">
        <div className="row" style={{ padding: '10px 12px', borderBottom: '1px solid var(--border)' }}>
          <strong style={{ fontSize: 13 }}>题库版本</strong>
          <div className="spacer" />
          <button className="btn sm" onClick={() => void loadBanks()}><RefreshCw size={12} /> 刷新</button>
          <button className="btn sm primary" onClick={() => setCreating(true)}><Plus size={12} /> 新建草稿</button>
        </div>
        {banks.length === 0
          ? <Empty text="尚无题库；先导入资料，再创建题库草稿。" />
          : (
            <table className="table">
              <thead><tr><th>#</th><th>名称</th><th>状态</th><th>题数</th><th>操作</th></tr></thead>
              <tbody>
                {banks.map(b => (
                  <tr key={b.id}>
                    <td>{b.number}</td>
                    <td><a href="#" onClick={e => { e.preventDefault(); void loadDetail(b) }}>{b.name}</a></td>
                    <td><Badge tone={STATUS_TONE[b.status]}>{STATUS_LABEL[b.status] || b.status}</Badge></td>
                    <td>{b.question_count}</td>
                    <td>
                      <div className="row">
                        {b.status === 'draft' && (
                          <button className="btn sm primary" onClick={() => void publish(b)}
                                  disabled={b.question_count === 0}>发布</button>
                        )}
                        {b.status === 'published' && (
                          <button className="btn sm" onClick={() => void retire(b)}>停用</button>
                        )}
                        <button className="btn sm" onClick={() => void loadDetail(b)}>详情</button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
      </section>

      {detail && (
        <section className="card">
          <div className="row" style={{ padding: '10px 12px', borderBottom: '1px solid var(--border)' }}>
            <strong style={{ fontSize: 13 }}>《{detail.bank.name}》题目</strong>
            <Badge tone={STATUS_TONE[detail.bank.status]}>{STATUS_LABEL[detail.bank.status]}</Badge>
            <div className="spacer" />
            {detail.bank.status === 'draft' && (
              <>
                <button className="btn sm" onClick={() => setGenerating(true)} disabled={!caps?.cloud_enabled}
                        title={caps?.cloud_enabled ? '' : '云调用未开启，无法 AI 生成；可手工建题'}>
                  <Wand2 size={12} /> AI 生成草稿
                </button>
                <button className="btn sm primary" onClick={() => setEditing('new')}><Plus size={12} /> 手工加题</button>
              </>
            )}
          </div>
          {detail.questions.length === 0
            ? <Empty text="草稿题库还没有题目。" />
            : detail.questions.map((q, i) => (
              <div className="list-row" key={q.id} style={{ alignItems: 'flex-start' }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 500 }}>{i + 1}. {q.stem}</div>
                  <div className="small muted">
                    {(['A', 'B', 'C', 'D'] as const).map(k => (
                      <span key={k} style={{ marginRight: 10, color: q.correct_option === k ? 'var(--green)' : undefined, fontWeight: q.correct_option === k ? 600 : 400 }}>
                        {k}. {q.options[k]}
                      </span>
                    ))}
                  </div>
                  <div className="small muted">解析：{q.explanation}</div>
                  <div className="row small muted" style={{ marginTop: 4, flexWrap: 'wrap' }}>
                    {q.category && <Badge>{q.category}</Badge>}
                    <Badge tone="blue">{q.difficulty}</Badge>
                    <Badge tone={q.status === 'published' ? 'green' : 'amber'}>{q.status === 'published' ? '已发布' : '草稿'}</Badge>
                    <span className="mono">v{q.version}</span>
                    {q.source_refs.map(r => <span className="mono" key={r.item_id}>来源: {r.source_locator}</span>)}
                  </div>
                </div>
                {q.status === 'draft' && (
                  <div className="row">
                    <button className="btn sm" onClick={() => setEditing(q)}>编辑</button>
                    <button className="btn sm" onClick={() => void removeQuestion(q)}>删除</button>
                  </div>
                )}
              </div>
            ))}
        </section>
      )}

      {creating && (
        <NameDialog onClose={() => setCreating(false)} onSubmit={name => createBank(name)} />
      )}
      {editing && detail && (
        <QuestionDialog
          question={editing === 'new' ? null : editing}
          bankId={detail.bank.id}
          knowledge={knowledge}
          onClose={() => setEditing(null)}
          onSaved={async () => { setEditing(null); await loadDetail(detail.bank); await loadBanks() }}
        />
      )}
      {generating && selected && (
        <GenerateDialog
          knowledge={knowledge}
          bankId={selected.id}
          onClose={() => setGenerating(false)}
          onGenerated={async msg => {
            setGenerating(false)
            setNotice(msg)
            if (selected) await loadDetail(selected)
            await loadBanks()
          }}
          runGenerate={runGenerate}
        />
      )}
    </div>
  )
}

function NameDialog({ onClose, onSubmit }: { onClose: () => void; onSubmit: (name: string) => Promise<void> }) {
  const [name, setName] = useState('')
  const [error, setError] = useState('')
  return (
    <Dialog title="新建题库草稿" onClose={onClose}>
      {error && <div className="alert error">{error}</div>}
      <div className="field">
        <label htmlFor="bank-name">题库名称</label>
        <input id="bank-name" className="input" value={name} onChange={e => setName(e.target.value)}
               placeholder="例如：服饰导购原始题库 第1版" />
      </div>
      <div className="dialog-actions">
        <button className="btn" onClick={onClose}>取消</button>
        <button className="btn primary" disabled={!name.trim()} onClick={async () => {
          try { await onSubmit(name.trim()) } catch (e) { setError(e instanceof ApiError ? e.message : '创建失败') }
        }}>创建</button>
      </div>
    </Dialog>
  )
}

function QuestionDialog({ question, bankId, knowledge, onClose, onSaved }: {
  question: Question | null; bankId: string; knowledge: KnowledgeLite[]
  onClose: () => void; onSaved: () => Promise<void>
}) {
  const [stem, setStem] = useState(question?.stem || '')
  const [options, setOptions] = useState({ A: '', B: '', C: '', D: '', ...(question?.options || {}) })
  const [correct, setCorrect] = useState(question?.correct_option || 'A')
  const [explanation, setExplanation] = useState(question?.explanation || '')
  const [category, setCategory] = useState(question?.category || '')
  const [difficulty, setDifficulty] = useState(question?.difficulty || 'medium')
  const [refs, setRefs] = useState<string[]>(question?.source_refs.map(r => r.item_id) || [])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const save = async () => {
    setBusy(true); setError('')
    try {
      const body = {
        stem, options, correct_option: correct, explanation, category, difficulty,
        source_refs: refs.map(id => ({ item_id: id })),
      }
      if (question) {
        await api_patch(`/admin/questions/${question.id}`, { ...body, expected_version: question.version })
      } else {
        await post(`/admin/banks/${bankId}/questions`, body)
      }
      await onSaved()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '保存失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog title={question ? `编辑题目（v${question.version}）` : '手工新建题目'} onClose={onClose} wide>
      {error && <div className="alert error">{error}</div>}
      <div className="field">
        <label htmlFor="q-stem">题干</label>
        <textarea id="q-stem" className="textarea" value={stem} onChange={e => setStem(e.target.value)} />
      </div>
      <div className="grid-2">
        {(['A', 'B', 'C', 'D'] as const).map(k => (
          <div className="field" key={k}>
            <label htmlFor={`opt-${k}`}>
              <input type="radio" name="correct" checked={correct === k} onChange={() => setCorrect(k)}
                     style={{ marginRight: 6 }} />
              选项 {k}（勾选为正确答案）
            </label>
            <input id={`opt-${k}`} className="input" value={options[k]}
                   onChange={e => setOptions(o => ({ ...o, [k]: e.target.value }))} />
          </div>
        ))}
      </div>
      <div className="field">
        <label htmlFor="q-expl">解析</label>
        <textarea id="q-expl" className="textarea" value={explanation} onChange={e => setExplanation(e.target.value)} />
      </div>
      <div className="grid-2">
        <div className="field">
          <label htmlFor="q-cat">业务主题</label>
          <input id="q-cat" className="input" value={category} onChange={e => setCategory(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="q-diff">难度</label>
          <select id="q-diff" className="select" value={difficulty} onChange={e => setDifficulty(e.target.value)}>
            <option value="easy">easy</option><option value="medium">medium</option><option value="hard">hard</option>
          </select>
        </div>
      </div>
      <div className="field">
        <label>资料来源（至少一条）</label>
        <div style={{ maxHeight: 160, overflowY: 'auto', border: '1px solid var(--border)', borderRadius: 6, padding: 6 }}>
          {knowledge.map(item => (
            <label key={item.id} className="row small" style={{ padding: '2px 4px', cursor: 'pointer' }}>
              <input type="checkbox" checked={refs.includes(item.id)}
                     onChange={e => setRefs(r => e.target.checked ? [...r, item.id] : r.filter(x => x !== item.id))} />
              <span className="mono muted">{item.source_locator}</span>
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{item.question}</span>
            </label>
          ))}
          {knowledge.length === 0 && <span className="small muted">暂无启用资料，请先在“资料”页导入。</span>}
        </div>
      </div>
      <div className="dialog-actions">
        <button className="btn" onClick={onClose}>取消</button>
        <button className="btn primary" disabled={busy} onClick={() => void save()}>保存草稿</button>
      </div>
    </Dialog>
  )
}

function GenerateDialog({ knowledge, bankId, onClose, onGenerated, runGenerate }: {
  knowledge: KnowledgeLite[]; bankId: string; onClose: () => void
  onGenerated: (msg: string) => Promise<void>
  runGenerate: (ids: string[], count: number, key: string) => Promise<Job>
}) {
  const [selected, setSelected] = useState<string[]>([])
  const [count, setCount] = useState(3)
  const [error, setError] = useState('')
  const [job, setJob] = useState<Job | null>(null)
  const [busy, setBusy] = useState(false)

  const start = async () => {
    setBusy(true); setError('')
    try {
      const key = `gen-${bankId.slice(0, 8)}-${selected.length}-${count}-${selected.slice(0, 3).join('').slice(0, 24)}`
      const created = await runGenerate(selected, count, key)
      setJob(created)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '入队失败')
    } finally {
      setBusy(false)
    }
  }

  const poll = async () => {
    if (!job) return
    const state = await get<Job>(`/jobs/${job.id}`)
    setJob(state)
    if (state.state === 'succeeded') {
      await onGenerated(`AI 生成完成：写入 ${state.result.created ?? 0} 道草稿，跳过 ${state.result.skipped ?? 0} 道未通过校验。请逐题人工确认后发布。`)
    } else if (state.state === 'failed' || state.state === 'needs_check') {
      setError(`任务${state.state === 'failed' ? '失败' : '结果未知待核对'}：${state.error_code || ''}（不会自动重发）`)
    }
  }

  return (
    <Dialog title="AI 生成选择题草稿" onClose={onClose} wide>
      <p className="small muted" style={{ marginBottom: 10 }}>
        单次最多 5 题；模型输出仅为草稿，必须人工编辑确认后才能发布。相同输入不会重复扣调用额度。
      </p>
      {error && <div className="alert error">{error}</div>}
      <div className="field">
        <label>选择资料（生成依据）</label>
        <div style={{ maxHeight: 200, overflowY: 'auto', border: '1px solid var(--border)', borderRadius: 6, padding: 6 }}>
          {knowledge.map(item => (
            <label key={item.id} className="row small" style={{ padding: '2px 4px', cursor: 'pointer' }}>
              <input type="checkbox" checked={selected.includes(item.id)}
                     onChange={e => setSelected(s => e.target.checked ? [...s, item.id] : s.filter(x => x !== item.id))} />
              <span className="mono muted">{item.source_locator}</span>
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{item.question}</span>
            </label>
          ))}
        </div>
      </div>
      <div className="field">
        <label htmlFor="gen-count">生成数量（1-5）</label>
        <input id="gen-count" type="number" min={1} max={5} className="input" style={{ width: 120 }}
               value={count} onChange={e => setCount(Math.min(5, Math.max(1, Number(e.target.value) || 1)))} />
      </div>
      {job && (
        <div className="alert info row">
          任务状态：<Badge tone={job.state === 'succeeded' ? 'green' : job.state === 'queued' || job.state === 'running' ? 'amber' : 'red'}>{job.state}</Badge>
          {(job.state === 'queued' || job.state === 'running') && (
            <button className="btn sm" onClick={() => void poll()}>查询进度</button>
          )}
          <span className="mono small">{job.id.slice(0, 8)}</span>
        </div>
      )}
      <div className="dialog-actions">
        <button className="btn" onClick={onClose}>关闭</button>
        <button className="btn primary" disabled={busy || selected.length === 0} onClick={() => void start()}>
          {busy ? '入队中…' : '开始生成'}
        </button>
      </div>
    </Dialog>
  )
}

async function api_patch(path: string, body: unknown) {
  const response = await fetch('/api/v1' + path, {
    method: 'PATCH', body: JSON.stringify(body), credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() },
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new ApiError(response.status, data.code || 'failed', data.message || '请求失败')
  return data
}

async function api_delete(path: string) {
  const response = await fetch('/api/v1' + path, {
    method: 'DELETE', credentials: 'same-origin', headers: { 'X-CSRF-Token': csrfToken() },
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new ApiError(response.status, data.code || 'failed', data.message || '请求失败')
  return data
}

function csrfToken(): string {
  const prefix = 'training_csrf='
  return document.cookie.split(';').map(v => v.trim()).find(v => v.startsWith(prefix))?.slice(prefix.length) || ''
}
