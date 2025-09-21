// frontend/components/ChatInput.jsx
import { useState } from 'react'

export default function ChatInput({ onSend, loading }) {
  const [value, setValue] = useState('')

  const send = () => {
    const text = value.trim()
    if (!text || loading) return
    onSend(text)
    setValue('')
  }

  const onKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      send()
    }
  }

  return (
    <div className="flex items-center gap-2 p-3 border-t bg-white rounded-b-2xl">
      <textarea
        className="flex-1 resize-none rounded-xl border p-3 outline-none focus:ring-2 focus:ring-blue-400"
        rows={1}
        placeholder="Type a message..."
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={onKeyDown}
        disabled={loading}
      />
      <button
        className="rounded-xl bg-blue-600 text-white px-4 py-2 disabled:opacity-50"
        onClick={send}
        disabled={loading}
      >
        Send
      </button>
    </div>
  )
}