import { useCallback, useEffect, useState } from 'react'
import { GraduationCap } from 'lucide-react'
import { ApiError, get } from '../lib/http.ts'
import { Badge } from '../components/ui.tsx'

type Eligibility = {
  can_apply: boolean; reasons: string[]; registered_hours: number
  first_exam_wait_hours: number; retake_wait_hours: number
  completed: number; required: number; next_apply_at: string | null
  enrolled_bank: { id: string; name: string; number: number } | null
  active_application: { id: string; status: string; round: number } | null
  last_failed_decision_at: string | null
}

const REASON_LABEL: Record<string, string> = {
  registration_wait: '注册未满168小时',
  learning_incomplete: '绑定题库尚未全部刷完',
  no_bank: '暂无已发布题库',
  not_started: '尚未开始学习（前往学习题库开始）',
  active_application: '已有进行中的考核申请',
  retake_wait: '上次考核未通过，补考等待中',
}

export default function ExamsPage() {
  const [eligibility, setEligibility] = useState<Eligibility | null>(null)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    try {
      setEligibility(await get<Eligibility>('/exams/eligibility'))
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '加载失败')
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const hours = eligibility?.registered_hours ?? 0
  const wait = eligibility?.first_exam_wait_hours ?? 168

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>最终考核</h1>
          <p>
            仅最终考核需要申请：注册满 {wait} 小时且完成绑定题库全部题目。
            每卷 {eligibility ? '20 题（16 原题客观 + 4 AI 变式主观）' : '…'}，管理员人工评分并作出最终裁决。
          </p>
        </div>
      </div>
      {error && <div className="alert error">{error}</div>}

      <div className="card card-pad" style={{ maxWidth: 640 }}>
        <div className="row" style={{ marginBottom: 10 }}>
          <GraduationCap size={16} className="muted" />
          <strong style={{ fontSize: 14 }}>申请资格（服务端实时计算）</strong>
          <div className="spacer" />
          {eligibility?.can_apply
            ? <Badge tone="green">可申请</Badge>
            : <Badge tone="amber">暂不可申请</Badge>}
        </div>
        {eligibility ? (
          <div className="stack" style={{ gap: 8 }}>
            <div className="row small">
              <span className="muted" style={{ width: 110 }}>注册时长</span>
              <span>{hours.toFixed(1)} / {wait} 小时</span>
              {hours >= wait && <Badge tone="green">已满足</Badge>}
            </div>
            <div className="row small">
              <span className="muted" style={{ width: 110 }}>学习完成</span>
              <span>{eligibility.completed} / {eligibility.required} 题</span>
              {eligibility.required > 0 && eligibility.completed >= eligibility.required && (
                <Badge tone="green">已刷完</Badge>
              )}
            </div>
            <div className="row small">
              <span className="muted" style={{ width: 110 }}>绑定题库</span>
              <span>{eligibility.enrolled_bank ? `《${eligibility.enrolled_bank.name}》` : '未绑定'}</span>
            </div>
            {eligibility.reasons.length > 0 && (
              <div className="alert warn" style={{ marginBottom: 0 }}>
                {eligibility.reasons.map(r => REASON_LABEL[r] || r).join('；')}
                {eligibility.next_apply_at && (
                  <>；最早申请时间：{new Date(eligibility.next_apply_at).toLocaleString('zh-CN')}</>
                )}
              </div>
            )}
            {eligibility.active_application && (
              <div className="alert info" style={{ marginBottom: 0 }}>
                当前申请状态：{eligibility.active_application.status}（第 {eligibility.active_application.round} 轮）
              </div>
            )}
          </div>
        ) : <span className="muted small">加载中…</span>}
      </div>
    </div>
  )
}
