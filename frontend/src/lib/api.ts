const base = (import.meta.env.VITE_API_URL || '').replace(/\/$/, '')

async function request(path: string, init?: RequestInit) {
  const response = await fetch(base + path, init)
  if (!response.ok) {
    const payload = await response.json().catch(() => null)
    const detail = payload?.error?.message ?? payload?.detail
    throw new Error(typeof detail === 'string' ? detail : 'Request failed (' + response.status + ')')
  }
  return response
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  return (await request(path, init)).json()
}

export function json(body: unknown, signal?: AbortSignal): RequestInit {
  return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal }
}

export function url(path: string, values: Record<string, string | undefined>) {
  return path + '?' + new URLSearchParams(Object.entries(values).filter((entry): entry is [string, string] => Boolean(entry[1])))
}

export async function sse(
  path: string, init: RequestInit, receive: (event: string, data: unknown) => void,
) {
  const response = await request(path, init)
  const reader = response.body?.pipeThrough(new TextDecoderStream()).getReader()
  if (!reader) throw new Error('Response stream is unavailable')
  let buffer = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += value
      let boundary = /\r?\n\r?\n/.exec(buffer)
      while (boundary) {
        const block = buffer.slice(0, boundary.index)
        buffer = buffer.slice(boundary.index + boundary[0].length)
        const lines = block.split(/\r?\n/)
        const event = lines.find(line => line.startsWith('event:'))?.slice(6).trim() ?? 'message'
        const data = lines.filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n')
        if (data) receive(event, JSON.parse(data))
        boundary = /\r?\n\r?\n/.exec(buffer)
      }
    }
  } finally {
    await reader.cancel().catch(() => undefined)
    reader.releaseLock()
  }
}

export function errorText(error: unknown) {
  return error instanceof Error ? error.message : 'The request failed.'
}
