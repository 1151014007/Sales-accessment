import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { post, ApiError } from '../lib/http.ts'
import { useSession } from '../lib/session.tsx'

export default function LoginPage() {
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const { refresh } = useSession()
  const navigate = useNavigate()

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      if (mode === 'register') {
        await post('/auth/register', { username, password, display_name: displayName })
      }
      await post('/auth/login', { username, password })
      const user = await refresh()
      navigate(user?.role === 'admin' ? '/admin/knowledge' : '/learning')
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '请求失败，请重试')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login-wrap">
      <div className="login-card">
        <h1>电商导购培训平台</h1>
        <div className="sub">基于公司已审核案例的学习、考核与销售问答</div>
        <div className="login-tabs" role="tablist">
          <button role="tab" aria-selected={mode === 'login'} className={mode === 'login' ? 'on' : ''}
                  onClick={() => { setMode('login'); setError('') }}>登录</button>
          <button role="tab" aria-selected={mode === 'register'} className={mode === 'register' ? 'on' : ''}
                  onClick={() => { setMode('register'); setError('') }}>注册学员</button>
        </div>
        <form onSubmit={submit}>
          {error && <div className="alert error" role="alert">{error}</div>}
          <div className="field">
            <label htmlFor="username">用户名</label>
            <input id="username" className="input" value={username} autoComplete="username"
                   onChange={e => setUsername(e.target.value)} required minLength={3} maxLength={80} />
          </div>
          {mode === 'register' && (
            <div className="field">
              <label htmlFor="displayName">显示名称（可选）</label>
              <input id="displayName" className="input" value={displayName} maxLength={120}
                     onChange={e => setDisplayName(e.target.value)} />
            </div>
          )}
          <div className="field">
            <label htmlFor="password">密码</label>
            <input id="password" type="password" className="input" value={password}
                   autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                   onChange={e => setPassword(e.target.value)} required minLength={8} />
          </div>
          <button className="btn primary" style={{ width: '100%' }} disabled={busy} type="submit">
            {busy ? '请稍候…' : mode === 'login' ? '登录' : '注册并登录'}
          </button>
        </form>
        <p className="small muted" style={{ marginTop: 14 }}>
          注册仅创建学员账号；管理员由部署初始化生成。
        </p>
      </div>
    </div>
  )
}
