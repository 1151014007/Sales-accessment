import { useCallback, useEffect, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { ApiError, get, post } from '../lib/http.ts'
import { Badge, Dialog, Empty } from '../components/ui.tsx'

type Job = {
  id: string; kind: string; state: string; input_hash: string
  error_code: string | null; error_message: string; result: Record<string, unknown>
  has_response: boolean; created_at: string; updated_at: string | null
}
type Call = {
  id: string; category: string; state: string; request_key: string
  provider_usage: Record<string, number>; held_tokens: number; created_at: string
}

const STATE_TONE: Record<string, string> = {
  succeeded: 'green', failed: 'red', needs_check: 'amber', running: 'blue', queued: '',
  cancelled: '',
}
const KIND_LABEL: Record<string, string> = {
  generate_questions: '题库生成',
  generate_exam_questions: '考卷变式题',
  chat_reply: '销售问答',
  embed_knowledge: '向量索引',
}

export default function AdminJobsPage() {
  const [jobs, setJobs] = useState<Job[]>([])
  const [stateFilter, setStateFilter] = useState('')
  const [error, setError] = useState('')
  const [detail, setDetail] = useState<{ job: Job; calls: Call[] } | null>(null)
  const [reconciling, setReconciling] = useState<Call | null>(null)

  const load = useCallback(async () => {
    try {
      const params = stateFilter ? `?state=${stateFilter}` : ''
      const data = await get<{ items: Job[] }>(`/admin/jobs${params}`)
      setJobs(data.items)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '加载失败')
    }
  }, [stateFilter])

  useEffect(() => { void load() }, [load])

  const openDetail = async (job: Job) => {
    const calls = await get<{ items: Call[] }>(`/admin/jobs/${job.id}/calls`)
    setDetail({ job, calls: calls.items })
  }

  const reprocess = async (job: Job) => {
    setError('')
    try {
      await post(`/admin/jobs/${job.id}/reprocess`)
      await load()
      if (detail) await openDetail(job)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '重处理失败')
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>AI 任务与调用</h1>
          <p>所有真实模型调用的持久账本；未知结果不自动重发，需人工核对结算。</p>
        </div>
        <div className="row">
          <select className="select" style={{ width: 140 }} value={stateFilter}
                  onChange={e => setStateFilter(e.target.value)}>
            <option value="">全部状态</option>
            <option value="queued">queued</option>
            <option value="running">running</option>
            <option value="succeeded">succeeded</option>
            <option value="failed">failed</option>
            <option value="needs_check">needs_check</option>
          </select>
          <button className="btn sm" onClick={() => void load()}><RefreshCw size={12} /> 刷新</button>
        </div>
      </div>

      {error && <div className="alert error" role="alert">{error}</div>}

      <section className="card">
        {jobs.length === 0
          ? <Empty text="暂无 AI 任务。云调用默认关闭；开启后可在题库页发起生成任务。" />
          : (
            <table className="table">
              <thead>
                <tr><th>类型</th><th>状态</th><th>错误</th><th>创建时间</th><th>操作</th></tr>
              </thead>
              <tbody>
                {jobs.map(job => (
                  <tr key={job.id}>
                    <td>
                      <div>{KIND_LABEL[job.kind] || job.kind}</div>
                      <div className="mono muted">{job.id.slice(0, 8)}</div>
                    </td>
                    <td><Badge tone={STATE_TONE[job.state]}>{job.state}</Badge></td>
                    <td className="small muted">{job.error_code || '—'}</td>
                    <td className="small muted">{new Date(job.created_at).toLocaleString('zh-CN')}</td>
                    <td>
                      <div className="row">
                        <button className="btn sm" onClick={() => void openDetail(job)}>调用账本</button>
                        {job.state === 'failed' && job.has_response && (
                          <button className="btn sm" onClick={() => void reprocess(job)}
                                  title="复用已保存响应本地重处理，不新增付费调用">重处理</button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
      </section>

      {detail && (
        <Dialog title={`任务 ${detail.job.id.slice(0, 8)} 调用账本`} onClose={() => setDetail(null)} wide>
          <div className="row" style={{ marginBottom: 10 }}>
            <Badge tone={STATE_TONE[detail.job.state]}>{detail.job.state}</Badge>
            {detail.job.error_code && <Badge tone="red">{detail.job.error_code}</Badge>}
            <span className="small muted">{detail.job.error_message}</span>
          </div>
          {detail.calls.length === 0
            ? <p className="small muted">尚无外部调用记录。</p>
            : (
              <table className="table">
                <thead><tr><th>类别</th><th>状态</th><th>用量</th><th>操作</th></tr></thead>
                <tbody>
                  {detail.calls.map(call => (
                    <tr key={call.id}>
                      <td>{call.category}</td>
                      <td><Badge tone={call.state === 'unknown' ? 'amber' : call.state === 'succeeded' ? 'green' : ''}>{call.state}</Badge></td>
                      <td className="mono small">
                        {call.provider_usage?.total_tokens ?? `held ${call.held_tokens}`}
                      </td>
                      <td>
                        {call.state === 'unknown' && (
                          <button className="btn sm" onClick={() => setReconciling(call)}>人工结算</button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          <div className="dialog-actions">
            <button className="btn" onClick={() => setDetail(null)}>关闭</button>
          </div>
        </Dialog>
      )}

      {reconciling && detail && (
        <ReconcileDialog
          jobId={detail.job.id}
          call={reconciling}
          onClose={() => setReconciling(null)}
          onDone={async () => { setReconciling(null); await load(); await openDetail(detail.job) }}
        />
      )}
    </div>
  )
}

function ReconcileDialog({ jobId, call, onClose, onDone }: {
  jobId: string; call: Call; onClose: () => void; onDone: () => Promise<void>
}) {
  const [decision, setDecision] = useState<'not_charged' | 'charged_no_result'>('not_charged')
  const [note, setNote] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async () => {
    setBusy(true); setError('')
    try {
      await post(`/admin/jobs/${jobId}/reconcile`, { call_id: call.id, decision, note })
      await onDone()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '结算失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog title="未知调用人工结算" onClose={onClose}>
      <p className="small muted">
        依据供应商账单核对后作出结论；结算写入审计且不可改判，不会重发请求。
      </p>
      {error && <div className="alert error">{error}</div>}
      <div className="field">
        <label>结论</label>
        <select className="select" value={decision}
                onChange={e => setDecision(e.target.value as typeof decision)}>
          <option value="not_charged">未扣费（not_charged）</option>
          <option value="charged_no_result">已扣费但无结果（charged_no_result）</option>
        </select>
      </div>
      <div className="field">
        <label htmlFor="rec-note">核对依据（至少12字）</label>
        <textarea id="rec-note" className="textarea" value={note}
                  onChange={e => setNote(e.target.value)} />
      </div>
      <div className="dialog-actions">
        <button className="btn" onClick={onClose}>取消</button>
        <button className="btn primary" disabled={busy || note.trim().length < 12}
                onClick={() => void submit()}>确认结算</button>
      </div>
    </Dialog>
  )
}
