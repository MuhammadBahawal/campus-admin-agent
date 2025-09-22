import { useState } from 'react'
import { useRouter } from 'next/router'

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || 'http://127.0.0.1:8000'

export default function LoginPage() {
  const router = useRouter()
  const [mode, setMode] = useState('login') // 'login' | 'signup'
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [name, setName] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const submit = async (e) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const url = mode === 'signup' ? `${API_BASE}/auth/signup` : `${API_BASE}/auth/login`
      const body = mode === 'signup' ? { email, password, name: name || undefined } : { email, password }
      const res = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      const text = await res.text()
      if (!res.ok) {
        let msg = 'Request failed'
        try {
          const j = JSON.parse(text)
          const d = j?.detail ?? j?.message ?? j?.error ?? j
          msg = typeof d === 'string' ? d : JSON.stringify(d)
        } catch (_) {
          msg = text || msg
        }
        throw new Error(msg)
      }
      const json = text ? JSON.parse(text) : {}
      if (json && json.access_token) {
        if (typeof window !== 'undefined') localStorage.setItem('token', json.access_token)
        router.replace('/')
      } else {
        throw new Error('Invalid response from server')
      }
    } catch (err) {
      setError(err.message || 'Error')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen bg-gray-900 flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white rounded-2xl shadow p-6">
        <h1 className="text-xl font-semibold text-gray-800 mb-4 text-center">Campus Admin Agent</h1>
        <div className="flex justify-center gap-2 mb-6">
          <button
            className={`px-3 py-1.5 rounded ${mode==='login' ? 'bg-gray-900 text-white' : 'bg-gray-100 text-gray-700'}`}
            onClick={() => setMode('login')}
          >Login</button>
          <button
            className={`px-3 py-1.5 rounded ${mode==='signup' ? 'bg-gray-900 text-white' : 'bg-gray-100 text-gray-700'}`}
            onClick={() => setMode('signup')}
          >Sign Up</button>
        </div>

        <form onSubmit={submit} className="space-y-3">
          {mode === 'signup' && (
            <div>
              <label className="block text-sm text-gray-600 mb-1">Name (optional)</label>
              <input
                type="text"
                className="w-full border rounded px-3 py-2 outline-none focus:ring-2 focus:ring-blue-400"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="John Doe"
              />
            </div>
          )}
          <div>
            <label className="block text-sm text-gray-600 mb-1">Email</label>
            <input
              type="email"
              className="w-full border rounded px-3 py-2 outline-none focus:ring-2 focus:ring-blue-400"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@university.edu"
              required
            />
          </div>
          <div>
            <label className="block text-sm text-gray-600 mb-1">Password</label>
            <input
              type="password"
              className="w-full border rounded px-3 py-2 outline-none focus:ring-2 focus:ring-blue-400"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••"
              required
            />
          </div>

          {error && (
            <div className="text-sm text-red-600">{error}</div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full mt-2 rounded bg-blue-600 text-white py-2 disabled:opacity-50"
          >{loading ? 'Please wait…' : (mode === 'signup' ? 'Create account' : 'Login')}</button>
        </form>
      </div>
    </div>
  )
}
