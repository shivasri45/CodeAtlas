import { useEffect, useRef, useState } from 'react'
import { ArrowDown, ArrowRight, ArrowUpRight, FileCode2, GitCommitHorizontal, Github, Network } from 'lucide-react'
import { api, errorText, json, sse, url } from '../lib/api'
import type { Location, Repository, Workspace } from '../lib/types'
import { Button, LoadingStatus, Note, ProgressBar } from '../components/ui/primitives'
import CodingLandmarks from '../components/CodingLandmarks'

type Progress = { status: string; progress: number; message?: string; error_message?: string }

export default function Overview({ repo, workspace, repositoryPath, loadingRevision, onImported, openFile, openWorkspace }: {
  repo?: Repository; workspace?: Workspace; repositoryPath: string; loadingRevision: boolean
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
    { label: 'Tracked files', value: workspace ? total : repo?.file_count },
    { label: 'Graph nodes', value: workspace?.nodes.length },
    { label: 'Relationships', value: workspace?.edges.length },
    { label: 'Line coverage', value: coverage != null ? coverage + '%' : 'No report' },
  ]

  const importForm = (
    <section className="repository-import" aria-labelledby="import-title">
      <div className="section-title">
        <Github size={17} aria-hidden="true" />
        <h2 id="import-title">Import a repository</h2>
      </div>
      <form className="import-form" onSubmit={event => void startImport(event)}>
        <label htmlFor="repository-url">Public GitHub URL</label>
        <div className="import-controls">
          <input id="repository-url" type="url" placeholder="https://github.com/owner/repository"
            value={address} onChange={event => setAddress(event.target.value)} required />
          <Button type="submit" disabled={importing || !address.trim()} aria-busy={importing}>
            {importing ? 'Indexing…' : 'Import'}
            {!importing && <ArrowRight size={15} aria-hidden="true" />}
          </Button>
        </div>
      </form>
      {progress && <div className="import-progress">
        <div role="status"><span>{progress.message || progress.status}</span><strong>{progress.progress}%</strong></div>
        <ProgressBar label="Import progress" value={progress.progress} max={100} />
      </div>}
      {error && <Note error>{error}</Note>}
    </section>
  )

  return (
    <>
      <CodingLandmarks>
        <div className="survey-title surface">
          <h1 id="atlas-heading">Code atlas</h1>
          <p>Choose a landmark to explore the building blocks of a codebase.</p>
          {workspace ? <Button onClick={openWorkspace}>Open code graph <ArrowRight size={16} aria-hidden="true" /></Button>
            : <a className="button button-primary" href="#repository-url">Import a repository <ArrowDown size={16} aria-hidden="true" /></a>}
        </div>
      </CodingLandmarks>

      <div className={repo ? 'repository-header surface' : 'repository-header repository-empty surface'}>
        <div className="repository-intro">
          <h2>{repo?.name || 'Explore your repository'}</h2>
          {workspace ? (
            <div className="revision-caption">
              <GitCommitHorizontal size={16} aria-hidden="true" />
              <code title={workspace.commit_sha}>{workspace.commit_sha.slice(0, 8)}</code>
              <span>Indexed revision</span>
            </div>
          ) : loadingRevision ? <LoadingStatus>Loading the selected revision…</LoadingStatus> : (
            <p>{repo
              ? repo.status === 'ready' ? 'Revision data unavailable.' : repo.error_message || repo.status_message || 'This repository is being indexed.'
              : 'Import a public Python repository to explore its dependency graph and inspect source at a specific commit.'}</p>
          )}
        </div>
        {workspace && (
          <section className="revision-readout" aria-labelledby="readout-title">
            <h2 id="readout-title">Revision summary</h2>
            <dl>{metrics.map(({ label, value }) => (
              <div key={label}><dt>{label}</dt><dd>{value == null ? '—' : value.toLocaleString()}</dd></div>
            ))}</dl>
          </section>
        )}
        {!repo && importForm}
      </div>

      {workspace && (
        <div className="evidence-index surface">
          <section aria-labelledby="languages-title">
            <div className="evidence-heading">
              <h2 id="languages-title">Languages</h2>
              <span>{total.toLocaleString()} files</span>
            </div>
            {total > 0 ? (
              <>
                <div className="language-bar" aria-hidden="true">{workspace.languages.map((entry, index) => (
                  <span className={'language-color language-color-' + index % 5} key={entry.name}
                    style={{ flexGrow: entry.files }} />
                ))}</div>
                <ul className="language-list">{workspace.languages.map((entry, index) => (
                  <li key={entry.name}>
                    <span className={'legend-dot language-color language-color-' + index % 5} aria-hidden="true" />
                    <span>{entry.name}</span><strong>{entry.files}</strong><small>{Math.round(entry.files / total * 100)}%</small>
                  </li>
                ))}</ul>
              </>
            ) : <Note>No tracked language data for this revision.</Note>}
          </section>
          <section aria-labelledby="hotspots-title">
            <div className="evidence-heading">
              <h2 id="hotspots-title">Hotspot files</h2>
              <span>By complexity</span>
            </div>
            {workspace.hotspots.length ? (
              <ul className="hotspots">
                {workspace.hotspots.slice(0, 6).map(item => (
                  <li key={item.path}>
                    <button onClick={() => openFile({ file_path: item.path, start_line: 1, end_line: 1 })}>
                      <FileCode2 size={16} aria-hidden="true" />
                      <span className="hotspot-path" title={item.path}>{item.path}</span>
                      <small>{item.symbols} {item.symbols === 1 ? 'symbol' : 'symbols'}</small>
                      <strong><span className="sr-only">Complexity </span>{item.complexity}</strong>
                      <ArrowUpRight size={15} aria-hidden="true" />
                    </button>
                  </li>
                ))}
              </ul>
            ) : <Note>No Python hotspots at this revision.</Note>}
          </section>
        </div>
      )}

      {repo && (
        <div className="overview-tools surface">
          {importForm}
          {workspace && <section className="summary-card" aria-labelledby="summary-title">
            <div className="section-title"><Network size={17} aria-hidden="true" /><h2 id="summary-title">Architecture summary</h2></div>
            <p>Generate a walkthrough of this revision’s code graph.</p>
            <Button variant="secondary" disabled={summarizing} aria-busy={summarizing} onClick={() => void summarize()}>
              {summarizing ? 'Generating…' : summary ? 'Regenerate' : 'Generate summary'}
            </Button>
            {summaryError && <Note error>{summaryError}</Note>}
            {summary && <p className="rich-text">{summary}</p>}
          </section>}
        </div>
      )}
    </>
  )
}
