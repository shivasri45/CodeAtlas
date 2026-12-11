import { useEffect, useState } from 'react'
import Editor, { loader, type OnMount } from '@monaco-editor/react'
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api'
import 'monaco-editor/esm/vs/basic-languages/python/python.contribution'
import 'monaco-editor/esm/vs/basic-languages/javascript/javascript.contribution'
import 'monaco-editor/esm/vs/basic-languages/typescript/typescript.contribution'
import 'monaco-editor/esm/vs/basic-languages/markdown/markdown.contribution'
import 'monaco-editor/esm/vs/basic-languages/xml/xml.contribution'
import EditorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker'
import { FileCode2 } from 'lucide-react'
import { api, errorText, url } from '../lib/api'
import type { Location } from '../lib/types'
import { LoadingStatus, Note } from './ui/primitives'

window.MonacoEnvironment = { getWorker: () => new EditorWorker() }
loader.config({ monaco })

export default function SourceEditor({ location, repositoryPath, revision, theme }: {
  location?: Location; repositoryPath: string; revision: string; theme: string
}) {
  const path = location?.file_path
  const [content, setContent] = useState<{ file: string; text: string }>()
  const [error, setError] = useState('')
  const [editor, setEditor] = useState<monaco.editor.IStandaloneCodeEditor>()
  const mount: OnMount = instance => setEditor(instance)

  useEffect(() => {
    setContent(undefined)
    setError('')
    if (!path) return
    const controller = new AbortController()
    api<{ content: string; file_path: string }>(url(repositoryPath + '/source', { path, ref: revision }), {
      signal: controller.signal,
    }).then(value => setContent({ file: value.file_path, text: value.content }))
      .catch(cause => { if (!controller.signal.aborted) setError(errorText(cause)) })
    return () => controller.abort()
  }, [path, repositoryPath, revision])

  useEffect(() => {
    if (!editor || !content || !location) return
    const model = editor.getModel()
    if (!model) return
    const first = Math.max(1, location.start_line)
    const last = Math.min(model.getLineCount(), location.end_line)
    if (first > last) return
    const highlight = editor.createDecorationsCollection([{
      range: new monaco.Range(first, 1, last, model.getLineMaxColumn(last)),
      options: { isWholeLine: true, className: 'evidence-line', linesDecorationsClassName: 'evidence-gutter' },
    }])
    editor.revealLineInCenter(first, monaco.editor.ScrollType.Immediate)
    return () => highlight.clear()
  }, [editor, content, location])

  if (!path) return <div className="pane-empty"><FileCode2 size={32} /><h3>Open a source file</h3><p>Choose a graph node, a file, or a citation.</p></div>
  if (error) return <Note error>{error}</Note>
  if (!content) return <LoadingStatus>Loading source…</LoadingStatus>
  const extension = path.split('.').at(-1)?.toLowerCase() ?? ''
  const languages: Record<string, string> = {
    py: 'python', pyi: 'python', js: 'javascript', jsx: 'javascript', mjs: 'javascript', cjs: 'javascript',
    ts: 'typescript', tsx: 'typescript', mts: 'typescript', cts: 'typescript',
    md: 'markdown', rst: 'markdown', xml: 'xml',
  }
  const language = languages[extension] ?? 'plaintext'
  return <Editor height="100%" language={language} value={content.text} theme={theme === 'dark' ? 'vs-dark' : 'light'}
    onMount={mount} options={{
      readOnly: true, automaticLayout: true, minimap: { enabled: false }, fontSize: 13,
      scrollBeyondLastLine: false, lineNumbersMinChars: 3, wordWrap: 'on', renderLineHighlight: 'none',
      padding: { top: 12 }, ariaLabel: 'Source code for ' + content.file,
    }} />
}
