export default function ChatMessage({ role, content, type, data, ts }) {
  const isUser = role === 'user'

  const bubbleBase = 'max-w-[85%] rounded-2xl px-4 py-3 shadow-sm'
  const bubbleColors = isUser ? 'bg-blue-100 text-blue-900' : 'bg-white text-gray-900 border'

  const renderStudents = (students = []) => {
    return (
      <div className="w-full">
        <div className="text-sm font-semibold mb-2">Students (total {students.length})</div>
        <div className="overflow-x-auto">
          <table className="min-w-full text-sm">
            <thead>
              <tr className="text-left text-gray-600">
                <th className="py-2 pr-4">ID</th>
                <th className="py-2 pr-4">Name</th>
                <th className="py-2 pr-4">Department</th>
                <th className="py-2 pr-4">Email</th>
              </tr>
            </thead>
            <tbody>
              {students.map((s) => (
                <tr key={s._id || s.student_id} className="border-t border-gray-200">
                  <td className="py-2 pr-4 font-mono text-xs md:text-sm">{s.student_id}</td>
                  <td className="py-2 pr-4">{s.name}</td>
                  <td className="py-2 pr-4">{s.department}</td>
                  <td className="py-2 pr-4">
                    <a href={`mailto:${s.email}`} className="text-blue-700 hover:underline">{s.email}</a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    )
  }

  return (
    <div className={`w-full flex ${isUser ? 'justify-end' : 'justify-start'} my-1`}>      
      {/* Row with avatar and bubble */}
      <div className={`flex items-start gap-3 ${isUser ? 'flex-row-reverse' : 'flex-row'} max-w-full`}>
        {/* Avatar dot */}
        <div className={`flex-shrink-0 w-8 h-8 rounded-full ${isUser ? 'bg-blue-600' : 'bg-gray-300'} mt-1`} />
        {/* Bubble */}
        <div className={`${bubbleBase} ${bubbleColors}`}>
          {type === 'students' ? (
            renderStudents(data)
          ) : (
            <div className="whitespace-pre-wrap break-words">{content}</div>
          )}
          {ts && (
            <div className="mt-1 text-[10px] text-gray-400">{ts}</div>
          )}
        </div>
      </div>
    </div>
  )
}
