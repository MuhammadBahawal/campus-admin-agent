// frontend/pages/index.js
import { useEffect, useRef, useState } from 'react'
import ChatMessage from '../components/ChatMessage'
import ChatInput from '../components/ChatInput'

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || 'http://127.0.0.1:8000'

export default function Home() {
  const [messages, setMessages] = useState([
    { role: 'assistant', content: 'Hi! I am the Campus Admin Agent. How can I help you today?' }
  ])
  const [loading, setLoading] = useState(false)
  const scrollRef = useRef(null)
  const sessionIdRef = useRef('web')
  const [sessions, setSessions] = useState([])
  const [activeSession, setActiveSession] = useState(sessionIdRef.current)
  const [isAtBottom, setIsAtBottom] = useState(true)
  const [hasNewSinceScrollUp, setHasNewSinceScrollUp] = useState(false)

  const authHeaders = () => {
    const token = (typeof window !== 'undefined') ? localStorage.getItem('token') : null
    return token ? { Authorization: `Bearer ${token}` } : {}
  }

  // Auto-scroll to bottom on new messages (smooth)
  useEffect(() => {
    if (scrollRef.current && isAtBottom) {
      scrollRef.current.scrollTo({
        top: scrollRef.current.scrollHeight,
        behavior: 'smooth',
      })
    } else if (!isAtBottom) {
      setHasNewSinceScrollUp(true)
    }
  }, [messages, loading])

  const refreshSessions = async () => {
    try {
      const res = await fetch(`${API_BASE}/sessions`, { headers: { ...authHeaders() } })
      if (res.ok) setSessions(await res.json())
    } catch (_) {}
  }

  const renameSession = async (sid) => {
    const title = window.prompt('Rename chat title:')
    if (!title) return
    try {
      await fetch(`${API_BASE}/sessions/${sid}/title`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders() },
        body: JSON.stringify({ title })
      })
      await refreshSessions()
    } catch (_) {}
  }

  const deleteSession = async (sid) => {
    const ok = window.confirm('Delete this chat? This cannot be undone.')
    if (!ok) return
    try {
      const res = await fetch(`${API_BASE}/sessions/${sid}`, { method: 'DELETE', headers: { ...authHeaders() } })
      if (res.ok) {
        if (sessionIdRef.current === sid) {
          // If the active session was deleted, create a fresh chat for UX continuity
          await newChat()
        }
        await refreshSessions()
      }
    } catch (_) {}
  }

  // Load sessions list on mount
  useEffect(() => {
    // Redirect to /login if no token
    const token = (typeof window !== 'undefined') ? localStorage.getItem('token') : null
    if (!token) {
      if (typeof window !== 'undefined') window.location.href = '/login'
      return
    }
    const load = async () => {
      try {
        const res = await fetch(`${API_BASE}/sessions`, { headers: { ...authHeaders() } })
        if (res.ok) {
          const arr = await res.json()
          setSessions(arr)
        }
      } catch (_) {}
    }
    load()
  }, [])

  const loadSession = async (sid) => {
    try {
      const res = await fetch(`${API_BASE}/sessions/${sid}/messages`, { headers: { ...authHeaders() } })
      if (res.ok) {
        const arr = await res.json()
        // Only render user/assistant roles for chat; ignore 'system'
        const mapped = arr
          .filter(m => m.role === 'user' || m.role === 'assistant')
          .map(m => ({ role: m.role, content: m.content }))
        setMessages(mapped.length ? mapped : [{ role: 'assistant', content: 'New chat loaded. How can I help?' }])
        sessionIdRef.current = sid
        setActiveSession(sid)
        // refresh sessions list
        try {
          const res2 = await fetch(`${API_BASE}/sessions`, { headers: { ...authHeaders() } })
          if (res2.ok) setSessions(await res2.json())
        } catch (_) {}
      }
    } catch (e) {}
  }

  const newChat = async () => {
    try {
      const res = await fetch(`${API_BASE}/sessions/new`, { method: 'POST', headers: { ...authHeaders() } })
      if (res.ok) {
        const data = await res.json()
        const sid = data.session_id
        sessionIdRef.current = sid
        setActiveSession(sid)
        setMessages([{ role: 'assistant', content: 'New chat created. How can I help you today?' }])
        // refresh sessions list
        try {
          const res2 = await fetch(`${API_BASE}/sessions`, { headers: { ...authHeaders() } })
          if (res2.ok) setSessions(await res2.json())
        } catch (_) {}
      }
    } catch (_) {}
  }

  const onScroll = () => {
    if (!scrollRef.current) return
    const el = scrollRef.current
    const threshold = 24 // px tolerance from bottom
    const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - threshold
    setIsAtBottom(atBottom)
    if (atBottom) setHasNewSinceScrollUp(false)
  }

  const jumpToBottom = () => {
    if (!scrollRef.current) return
    scrollRef.current.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' })
    setIsAtBottom(true)
    setHasNewSinceScrollUp(false)
  }

  const sendSync = async (text) => {
    setLoading(true)
    // Auto-title if this looks like the first user message in a new chat
    if (messages.length === 1 && messages[0]?.role === 'assistant') {
      try {
        await fetch(`${API_BASE}/sessions/${sessionIdRef.current}/title`, {
          method: 'POST', headers: { 'Content-Type': 'application/json', ...authHeaders() }, body: JSON.stringify({ title: text.slice(0, 40) })
        })
        refreshSessions()
      } catch (_) {}
    }
    setMessages((prev) => [...prev, { role: 'user', content: text }])
    try {
      const res = await fetch(`${API_BASE}/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders() },
        body: JSON.stringify({ session_id: sessionIdRef.current, message: text }),
      })
      const data = await res.json()
      setMessages((prev) => [...prev, { role: 'assistant', content: data.response || '' }])
    } catch (e) {
      setMessages((prev) => [...prev, { role: 'assistant', content: 'Error contacting server.' }])
    } finally {
      setLoading(false)
    }
  }

  const sendStream = async (text) => {
    setLoading(true)
    // Auto-title if this looks like the first user message in a new chat
    if (messages.length === 1 && messages[0]?.role === 'assistant') {
      try {
        await fetch(`${API_BASE}/sessions/${sessionIdRef.current}/title`, {
          method: 'POST', headers: { 'Content-Type': 'application/json', ...authHeaders() }, body: JSON.stringify({ title: text.slice(0, 40) })
        })
        refreshSessions()
      } catch (_) {}
    }
    const userMessage = { role: 'user', content: text }
    const assistantMessage = { role: 'assistant', content: '' }
    setMessages((prev) => [...prev, userMessage, assistantMessage])

    try {
      const res = await fetch(`${API_BASE}/chat/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders() },
        body: JSON.stringify({ session_id: sessionIdRef.current, message: text }),
      })
      if (!res.body) throw new Error('No readable stream')
      const reader = res.body.getReader()
      const decoder = new TextDecoder('utf-8')

      let done = false
      let assistantText = ''
      while (!done) {
        const { value, done: doneReading } = await reader.read()
        done = doneReading
        const chunk = decoder.decode(value, { stream: true })
        const lines = chunk.split(/\n\n/).filter(Boolean)
        for (const ln of lines) {
          const trimmed = ln.trim()
          if (!trimmed.startsWith('data:')) continue
          const payload = trimmed.replace(/^data:\s*/, '')
          try {
            const obj = JSON.parse(payload)
            if (obj.token) {
              assistantText += obj.token
              setMessages((prev) => {
                const copy = [...prev]
                copy[copy.length - 1] = { role: 'assistant', content: assistantText }
                return copy
              })
            }
          } catch (_) {}
        }
      }

      // If the user meant "list all", fetch and render a pretty table
      const intendedListAll = /\blist all\b/i.test(text)
      const confirmedListing = /Listing\s+\d+\s+students\./i.test(assistantText)
      if (intendedListAll || confirmedListing) {
        try {
          const res2 = await fetch(`${API_BASE}/students`, { headers: { ...authHeaders() } })
          if (res2.ok) {
            const arr = await res2.json()
            setMessages((prev) => [...prev, { role: 'assistant', type: 'students', data: Array.isArray(arr) ? arr : [], content: '' }])
          } else {
            setMessages((prev) => [...prev, { role: 'assistant', content: 'Failed to fetch students list.' }])
          }
        } catch (e) {
          setMessages((prev) => [...prev, { role: 'assistant', content: 'Error loading students list.' }])
        }
      }
    } catch (e) {
      setMessages((prev) => [...prev, { role: 'assistant', content: 'Error contacting server.' }])
    } finally {
      setLoading(false)
    }
  }

  const onSend = (text) => {
    // Streaming by default
    return sendStream(text)
  }

  return (
    <div className="h-screen flex bg-gray-900">
      {/* Sidebar (ChatGPT style) */}
      <aside className="hidden md:flex w-72 flex-col bg-gray-900 border-r border-gray-700">
        <div className="p-4">
          <div className="text-white font-semibold text-lg">Campus Admin</div>
          <div className="text-gray-400 text-sm mt-1">AI Assistant</div>
        </div>
        <div className="px-4 pb-2">
          <button onClick={newChat} className="w-full px-3 py-2 rounded bg-emerald-600 text-white hover:bg-emerald-500 transition-colors">💬 New Chat</button>
        </div>
        <nav className="flex-1 p-2 text-sm overflow-y-auto">
          <div className="px-3 py-2 text-gray-400 text-xs uppercase">History</div>
          {sessions.map((s) => (
            <div key={s.session_id} className={`group rounded mb-1 ${activeSession === s.session_id ? 'bg-gray-800' : ''}`}>
              <button
                onClick={() => loadSession(s.session_id)}
                className={`w-full text-left px-3 py-2 rounded transition-colors ${activeSession === s.session_id ? 'text-white' : 'text-gray-300 hover:bg-gray-800'}`}
                title={s.session_id}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="truncate">{s.title || s.session_id}</div>
                  <div className="flex items-center gap-2 opacity-70">
                    <span onClick={(e) => { e.stopPropagation(); renameSession(s.session_id); }} className="text-xs text-gray-400 hover:text-gray-200 cursor-pointer" title="Rename">✎</span>
                    <span onClick={(e) => { e.stopPropagation(); deleteSession(s.session_id); }} className="text-xs text-red-400 hover:text-red-200 cursor-pointer" title="Delete">🗑</span>
                  </div>
                </div>
                <div className="text-xs text-gray-400 truncate">{s.last_ts}</div>
              </button>
            </div>
          ))}
        </nav>
        <div className="p-4 border-t border-gray-700">
          <div className="text-gray-400 text-xs">Campus Admin Agent v1.0</div>
        </div>
      </aside>

      {/* Main content - ChatGPT style */}
      <main className="flex-1 flex min-h-0 flex-col bg-white">
        {/* Header */}
        <header className="px-6 py-4 border-b border-gray-200 bg-white">
          <div className="flex items-center justify-between">
            <h1 className="text-xl font-semibold text-gray-800">Campus Admin Agent</h1>
            <div className="flex items-center space-x-2">
              <div className="w-2 h-2 bg-green-500 rounded-full"></div>
              <span className="text-sm text-gray-500">Online</span>
            </div>
          </div>
        </header>

        {/* Chat container - Full height with proper scrolling */}
        <div className="flex-1 min-h-0 flex flex-col">
          {/* Messages area with ChatGPT-style scrolling */}
          <div ref={scrollRef} onScroll={onScroll} className="relative flex-1 overflow-y-auto px-4 py-6 space-y-4 scrollbar-thin bg-gray-50">
            <div className="max-w-4xl mx-auto">
              {messages.map((m, idx) => (
                <ChatMessage key={idx} role={m.role} content={m.content} type={m.type} data={m.data} />
              ))}
              {loading && (
                <div className="w-full flex justify-start">
                  <div className="max-w-[80%] rounded-2xl px-4 py-3 bg-white shadow-sm border">
                    <div className="flex items-center space-x-2">
                      <div className="flex space-x-1">
                        <div className="w-2 h-2 bg-gray-400 rounded-full animate-bounce"></div>
                        <div className="w-2 h-2 bg-gray-400 rounded-full animate-bounce" style={{animationDelay: '0.1s'}}></div>
                        <div className="w-2 h-2 bg-gray-400 rounded-full animate-bounce" style={{animationDelay: '0.2s'}}></div>
                      </div>
                      <span className="text-gray-500 text-sm">Thinking...</span>
                    </div>
                  </div>
                </div>
              )}
            </div>
            {/* Jump to latest button */}
            {!isAtBottom && hasNewSinceScrollUp && (
              <div className="absolute left-1/2 -translate-x-1/2 bottom-4">
                <button onClick={jumpToBottom} className="px-3 py-1.5 rounded-full bg-gray-800 text-white text-sm shadow hover:bg-gray-700 transition-colors">
                  Jump to latest ↓
                </button>
              </div>
            )}
          </div>

          {/* Input area - ChatGPT style */}
          <div className="border-t border-gray-200 bg-white">
            <div className="max-w-4xl mx-auto">
              <ChatInput onSend={onSend} loading={loading} />
            </div>
          </div>
        </div>
      </main>
    </div>
  )
}