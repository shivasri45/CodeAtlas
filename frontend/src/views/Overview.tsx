import { useEffect, useRef, useState } from 'react'
import { Activity, Braces, ChevronRight, CircleCheck, Code2, FileCode2, GitFork, Github, Network, Sparkles } from 'lucide-react'
import { api, errorText, json, sse, url } from '../lib/api'
import type { Location, Repository, Workspace } from '../lib/types'
import { Button, Card, Note } from '../components/ui/primitives'

type Progress = { status: string; progress: number; message?: string; error_message?: string }
const colors = ['#8b71fa', '#3ed4e2', '#64a5ff', '#e9a95b', '#ef85ac', '#7890ae']

export default function Overview({ repo, workspace, repositoryPath, onImported, openFile, openWorkspace }: {
  repo?: Repository; workspace?: Workspace; repositoryPath: string
  onImported: (id: string) => void; openFile: (location: Location) => void; openWorkspace: () => void
}) {
  const [address, setAddress] = useState('')
  const [progress, setProgress] = useState<Progress>()
  const [error, setError] = useState('')
  const [importing, setImporting] = useState(false)
  const [summary, setSummary] = useState('')
  const [summaryError, setSummaryError] = useState('')
  const [summarizing, setSummarizing] = useState(false)
  const activeImport = useRef<AbortController>()
  const activeSummary = useRef<AbortController>()

  useEffect(() => () => activeImport.current?.abort(), [])
  useEffect(() => {
    setSummary('')
    setSummaryError('')
    setSummarizing(false)
    return () => activeSummary.current?.abort()
  }, [workspace?.commit_sha, repositoryPath])

  async function startImport(event: React.FormEvent) {
    event.preventDefault()
    const controller = new AbortController()
    activeImport.current = controller
    setImporting(true)
    setError('')
    setProgress(undefined)
    try {
      const imported = await api<Repository>('/api/repositories/import', json({ repo_url: address.trim() }, controller.signal))
      setProgress({ status: imported.status, progress: imported.progress, message: imported.status_message })
      let terminal = false
      await sse('/api/repositories/' + imported.id + '/status', { signal: controller.signal }, (event, data) => {
        if (event !== 'status') return
        const entry = data as Progress
        setProgress(entry)
        if (entry.status === 'ready') {
          terminal = true
          onImported(imported.id)
        }
        if (entry.status === 'failed') {
          terminal = true
          setError(entry.error_message || 'Repository import failed.')
        }
      })
      if (!terminal && !controller.signal.aborted) setError('The status stream ended. Refresh the repository list to check the import.')
    } catch (cause) {
      if (!controller.signal.aborted) setError(errorText(cause))
    } finally {
      if (!controller.signal.aborted) setImporting(false)
    }
  }

  async function summarize() {
    const controller = new AbortController()
    activeSummary.current = controller
    setSummarizing(true)
    setSummaryError('')
    try {
      const response = await api<{ summary: string }>(url(repositoryPath + '/architecture-summary', {
        ref: workspace?.commit_sha,
      }), { method: 'POST', signal: controller.signal })
      setSummary(response.summary)
    } catch (cause) {
      if (!controller.signal.aborted) setSummaryError(errorText(cause))
    } finally {
      if (!controller.signal.aborted) setSummarizing(false)
    }
  }

  const total = workspace?.languages.reduce((sum, language) => sum + language.files, 0) ?? 0
  const coverage = workspace?.health.coverage.line_coverage_percent
  const metrics = [
    { label: 'Source files', value: workspace ? total : repo?.file_count, icon: FileCode2, tone: 'violet',
      description: 'Tracked repository files' },
    { label: 'Indexed symbols', value: workspace?.nodes.length, icon: Braces, tone: 'blue',
      description: 'Definitions and file nodes' },
    { label: 'Relationships', value: workspace?.edges.length, icon: GitFork, tone: 'cyan',
      description: 'Internal graph edges' },
    { label: 'Line coverage', value: coverage == null ? undefined : coverage + '%', icon: Activity, tone: 'mint',
      description: workspace?.runtime_report_imported ? 'Measured source lines' : 'No runtime report' },
  ]
  return (
    <>
      <div className="page-title">
        <div><h1>Repository overview</h1><p>Explore structure, health, and evidence at a selected commit.</p></div>
        <Button variant="secondary" onClick={openWorkspace} disabled={!workspace}><Network size={17} />Open intelligence</Button>
      </div>
      <Card className="import-card">
        <div className="import-decoration" aria-hidden="true"><div className="orbit orbit-one" /><div className="orbit orbit-two" />
          <div className="import-emblem"><Network size={42} strokeWidth={1.5} /></div></div>
        <div className="import-content">
          <div className="import-heading"><span className="icon-tile violet"><Github size={22} /></span><div>
            <h2>Import a repository</h2><p>Index a public GitHub repository to explore its code graph.</p>
          </div></div>
          <form className="import-form" onSubmit={event => void startImport(event)}>
            <input aria-label="GitHub repository URL" type="url" placeholder="https://github.com/owner/repository"
              value={address} onChange={event => setAddress(event.target.value)} required />
            <Button type="submit" disabled={importing || !address.trim()}>{importing ? 'Indexing…' : 'Import repository'}</Button>
          </form>
          {progress && <div className="import-progress"><div><span>{progress.message || progress.status}</span><strong>{progress.progress}%</strong></div>
            <progress aria-label="Import progress" value={progress.progress} max={100} /></div>}
          {error && <Note error>{error}</Note>}
        </div>
      </Card>
      <div className="section-heading"><h2>Repository health</h2>{workspace &&
        <span className="pill healthy"><CircleCheck size={14} /> Indexed · {workspace.commit_sha.slice(0, 8)}</span>}</div>
      <div className="metric-grid">{metrics.map(({ label, value, icon: Icon, tone, description }) => (
        <Card key={label} className="metric">
          <div className="metric-top"><span>{label}</span><span className={'icon-tile ' + tone}><Icon size={18} /></span></div>
          <strong>{value == null ? '—' : value.toLocaleString()}</strong>
          <small>{description}</small>
        </Card>
      ))}</div>
      <div className="overview-bottom">
        <Card className="data-card">
          <div className="card-heading"><div><h2>Languages</h2><p>Tracked source by file count</p></div><Code2 size={19} /></div>
          {total > 0 ? <>
            <div className="language-bar">{workspace?.languages.map((entry, index) => <span key={entry.name} style={{
              width: (entry.files / total * 100) + '%', background: colors[index % colors.length],
            }} />)}</div>
            <div className="language-list">{workspace?.languages.map((entry, index) => <div key={entry.name}>
              <span className="legend-dot" style={{ background: colors[index % colors.length] }} /><span>{entry.name}</span>
              <strong>{entry.files}</strong><small>{Math.round(entry.files / total * 100)}%</small>
            </div>)}</div>
          </> : <Note>Language counts appear after indexing.</Note>}
        </Card>
        <Card className="data-card">
          <div className="card-heading"><div><h2>Hotspot files</h2><p>Ranked by cyclomatic complexity</p></div><Activity size={19} /></div>
          {workspace?.hotspots.length ? <div className="hotspots">
            {workspace.hotspots.slice(0, 6).map(item => <button key={item.path} onClick={() => openFile({ file_path: item.path, start_line: 1, end_line: 1 })}>
              <FileCode2 size={17} /><span title={item.path}>{item.path}<small>{item.symbols} symbols</small></span>
              <strong>{item.complexity}</strong><ChevronRight size={15} />
            </button>)}
          </div> : <Note>Indexed Python files appear here.</Note>}
        </Card>
      </div>
      <Card className="data-card summary-card">
        <div className="card-heading"><div><h2><Sparkles size={18} />Architecture summary</h2>
          <p>Generate a walkthrough from the graph at this commit.</p></div>
          <Button variant="secondary" disabled={!workspace || summarizing} onClick={() => void summarize()}>
            {summarizing ? 'Generating…' : summary ? 'Regenerate' : 'Generate summary'}
          </Button>
        </div>
        {summaryError && <Note error>{summaryError}</Note>}
        {summary && <p className="rich-text">{summary}</p>}
      </Card>
    </>
  )
}
