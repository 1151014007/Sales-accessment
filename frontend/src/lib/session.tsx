import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react'
import { get, type User } from './http.ts'

type SessionState = {
  user: User | null
  loading: boolean
  refresh: () => Promise<User | null>
  clear: () => void
}

const SessionContext = createContext<SessionState>({
  user: null, loading: true, refresh: async () => null, clear: () => {},
})

export function SessionProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)

  const refresh = useCallback(async () => {
    try {
      const me = await get<User>('/auth/me')
      setUser(me)
      return me
    } catch {
      setUser(null)
      return null
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void refresh()
    const onExpired = () => setUser(null)
    window.addEventListener('auth:expired', onExpired)
    return () => window.removeEventListener('auth:expired', onExpired)
  }, [refresh])

  return (
    <SessionContext.Provider value={{ user, loading, refresh, clear: () => setUser(null) }}>
      {children}
    </SessionContext.Provider>
  )
}

export function useSession() {
  return useContext(SessionContext)
}
