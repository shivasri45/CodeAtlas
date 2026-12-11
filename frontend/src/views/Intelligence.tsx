import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import { Braces, CircleStop, FileCode2, Maximize2, MessageSquareText, Minimize2, Network, Send, ShieldCheck } from 'lucide-react'
import GraphCanvas from '../components/GraphCanvas'
import { Button, LoadingStatus, Note, Select } from '../components/ui/primitives'
import { errorText, json, sse } from '../lib/api'
import type { Impact, Location, Repository, Verification, Workspace } from '../lib/types'

const SourceEditor = lazy(() => import('../components/SourceEditor'))
type Turn = { question: string; answer: string; verification?: Verification; error?: string; finished: boolean; evidenceFound?: boolean; reviewing?: boolean }

const citationPath = String.raw`(?:[^\[\]【】:\r\n]|\[[^\[\]:\r\n]+\]|\[\[[^\[\]:\r\n]+\]\])+`
const citationContent = citationPath + String.raw`:\d{1,18}(?:-\d{1,18})?`
const answerMarkup = new RegExp('(' + String.raw`\[` + citationContent + String.raw`\]|` + '`[^`\\n]+`|\\*\\*[^*\\n]+\\*\\*)', 'g')
const alternateCitation = new RegExp('【(' + citationContent + ')】', 'g')

function ChatAnswer({ turn, onLocation }: { turn: Turn; onLocation: (location: Location) => void }) {
  const citations = new Map(turn.verification?.citations.map(citation => [citation.raw_citation, citation]))
  const text = turn.answer.replace(/&(?:#x20|#32|nbsp);/gi, ' ')
    .replace(alternateCitation, '[$1]')
  const visible = turn.finished || turn.error ? text : text.replace(/[\[【][^\[\]【】\n]*$/, '')
  return <div className="rich-text chat-answer">{visible.split(answerMarkup).map((part, index) => {
    if (index % 2 === 0) return part
    if (part.startsWith('`')) return <code key={index}>{part.slice(1, -1)}</code>
    if (part.startsWith('**')) return <strong key={index}>{part.slice(2, -2)}</strong>
    const citation = citations.get(part)
    const label = part.slice(1, -1).split(/[\\/]/).at(-1)
    if (!citation || citation.status === 'CONTRADICTED' || citation.status === 'INSUFFICIENT_EVIDENCE') {
      return <span key={index} className={'chat-citation' + (citation ? ' unverified' : '')}
        title={citation?.reason || part}>{label}{citation ? ' (unverified)' : ''}</span>
    }
    return <button key={index} type="button" className={'chat-citation ' + (citation.status === 'INFERRED' ? 'unverified' : '')}
      title={citation.reason} aria-label={'Open ' + part.slice(1, -1)} onClick={() => onLocation(citation)}>
      {label}{citation.status === 'INFERRED' ? ' (inferred)' : ''}
    </button>
  })}</div>
}

export default function Intelligence({ workspace, repo, revision, repositoryPath, location, onLocation, sourceJump, finishSourceJump, impact, theme, loadingRevision }: {
  workspace?: Workspace; repo?: Repository; revision: string; repositoryPath: string
  location?: Location; onLocation: (location: Location) => void; impact?: Impact; theme: string
  sourceJump: boolean; finishSourceJump: () => void; loadingRevision: boolean
}) {
  const [sizes, setSizes] = useState([31, 38, 31])
  const [graphExpanded, setGraphExpanded] = useState(false)
  const expanded = graphExpanded && Boolean(workspace)
  const layout = useRef<HTMLDivElement>(null)
  const graphPane = useRef<HTMLElement>(null)
  const graphSizeButton = useRef<HTMLButtonElement>(null)
  const sourcePane = useRef<HTMLElement>(null)
  const sourceHeading = useRef<HTMLHeadingElement>(null)
  const [question, setQuestion] = useState('')
  const [turns, setTurns] = useState<Turn[]>([])
  const [pending, setPending] = useState(false)
  const controller = useRef<AbortController>()
  const transcript = useRef<HTMLDivElement>(null)
  const direct = useMemo(() => impact?.directly_affected.map(item => item.symbol_id) || [], [impact])
  const transitive = useMemo(() => impact?.transitively_affected.map(item => item.symbol_id) || [], [impact])
  const files = useMemo(() => [...new Set(workspace?.nodes.map(node => node.file_path) || [])].sort(), [workspace])
  const nodeCount = workspace?.nodes.length ?? 0

  useEffect(() => () => controller.current?.abort(), [])
  useEffect(() => {
    if (transcript.current) transcript.current.scrollTop = transcript.current.scrollHeight
  }, [turns])
  useEffect(() => {
    if (!sourceJump) return
    finishSourceJump()
    if (expanded) return
    const pane = sourcePane.current
    if (!location || !pane || !matchMedia('(max-width: 650px)').matches || pane.contains(document.activeElement)) return
    sourceHeading.current?.focus({ preventScroll: true })
    pane.scrollIntoView({ block: 'start' })
  }, [sourceJump, finishSourceJump, location, expanded])

  useEffect(() => {
    if (!expanded) return
    graphPane.current?.scrollIntoView({ block: 'start' })
    function restoreOnEscape(event: KeyboardEvent) {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      setGraphExpanded(false)
      graphSizeButton.current?.focus({ preventScroll: true })
    }
    window.addEventListener('keydown', restoreOnEscape)
    return () => window.removeEventListener('keydown', restoreOnEscape)
  }, [expanded])

  function resize(boundary: number, delta: number, original: number[]) {
    const amount = Math.min(original[boundary + 1] - 16, Math.max(16 - original[boundary], delta))
    const next = [...original]
    next[boundary] += amount
    next[boundary + 1] -= amount
    setSizes(next)
  }

  function sash(boundary: number) {
    return <div role="separator" aria-label={boundary === 0 ? 'Resize graph and source' : 'Resize source and chat'}
      aria-orientation="vertical" tabIndex={0} className="sash"
      onKeyDown={event => {
        if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
          event.preventDefault()
          resize(boundary, event.key === 'ArrowLeft' ? -2 : 2, sizes)
        }
      }}
      onPointerDown={event => {
        const element = event.currentTarget
        const width = layout.current?.clientWidth || 1
        const start = event.clientX
        const original = sizes
        element.setPointerCapture(event.pointerId)
        const move = (next: PointerEvent) => resize(boundary, 100 * (next.clientX - start) / width, original)
        const finish = () => element.removeEventListener('pointermove', move)
        element.addEventListener('pointermove', move)
        element.addEventListener('lostpointercapture', finish, { once: true })
      }} />
  }

  async function ask(text: string) {
    if (!text || !repo || !workspace || controller.current) return
    const current = new AbortController()
    controller.current = current
    setPending(true)
    setQuestion(draft => draft.trim() === text ? '' : draft)
    setTurns(previous => [...previous, { question: text, answer: '', finished: false }])
    const update = (change: (turn: Turn) => Turn) => setTurns(previous =>
      previous.map((turn, index) => index === previous.length - 1 ? change(turn) : turn),
    )
    let completed = false
    let buffered = ''
    let frame: number | undefined
    let timedOut = false
    let watchdog: ReturnType<typeof setTimeout> | undefined
    function watchForProgress() {
      clearTimeout(watchdog)
      watchdog = setTimeout(() => {
        timedOut = true
        current.abort()
      }, 60_000)
    }
    function showText() {
      frame = undefined
      const text = buffered
      buffered = ''
      if (text) update(turn => ({ ...turn, answer: turn.answer + text }))
    }
    try {
      watchForProgress()
      await sse('/api/chat', json({
        repository_id: repo.id, commit_sha: workspace.commit_sha, query: text,
        previous_questions: turns.filter(turn => turn.finished).slice(-2).map(turn => turn.question),
      }, current.signal),
        (event, data) => {
          watchForProgress()
          if (event === 'context') update(turn => ({ ...turn, evidenceFound: true }))
          if (event === 'review') update(turn => ({ ...turn, reviewing: true }))
          if (event === 'token') {
            buffered += (data as { token: string }).token
            frame ??= requestAnimationFrame(showText)
          }
          if (event === 'citations') {
            if (frame !== undefined) cancelAnimationFrame(frame)
            showText()
            const verification = data as Verification
            update(turn => ({ ...turn, answer: verification.answer ?? turn.answer, verification, reviewing: false }))
          }
          if (event === 'error') throw new Error((data as { detail: string }).detail)
          if (event === 'done') { completed = true; update(turn => ({ ...turn, finished: true })) }
        })
      if (!completed && !current.signal.aborted) update(turn => ({ ...turn, error: 'The response stream ended before verification.' }))
    } catch (cause) {
      if (!completed) update(turn => ({
        ...turn,
        error: timedOut ? 'Evidence Chat stopped responding. Try again.'
          : current.signal.aborted ? 'Answer stopped.' : errorText(cause),
      }))
    } finally {
      clearTimeout(watchdog)
      if (frame !== undefined) cancelAnimationFrame(frame)
      showText()
      controller.current = undefined
      setPending(false)
    }
  }

  return <>
    <div className="page-title intelligence-title"><div><h1>Intelligence workspace</h1><p>Trace dependencies, inspect source, and verify answers against the selected commit.</p></div>
      {impact && <span className="pill warning"><Network size={14} />{impact.risk_level} impact overlay</span>}</div>
    <div className={'split-panes' + (expanded ? ' graph-expanded' : '')} ref={layout}
      style={expanded ? undefined : { gridTemplateColumns: sizes.map(value => 'minmax(0,' + value + 'fr)').join(' 7px ') }}>
      <section className="surface pane code-graph-pane" ref={graphPane} aria-labelledby="code-graph-heading">
        <header className="pane-header"><Network size={17} /><h2 id="code-graph-heading">Code graph</h2>
          <div className="graph-pane-actions">
            {nodeCount > 0 && <span>{nodeCount} indexed</span>}
            {workspace && <Button ref={graphSizeButton} variant="ghost" className="graph-size-button"
              aria-label={expanded ? 'Restore split view' : 'Expand graph'} title={expanded ? 'Restore split view (Esc)' : 'Expand graph'}
              onClick={() => setGraphExpanded(value => !value)}>
              {expanded ? <Minimize2 size={15} aria-hidden="true" /> : <Maximize2 size={15} aria-hidden="true" />}
              {expanded ? 'Restore split view' : 'Expand'}
            </Button>}
          </div>
        </header>
        {workspace ? <GraphCanvas nodes={workspace.nodes} edges={workspace.edges} onNode={onLocation} light={theme === 'light'}
          direct={direct} transitive={transitive} /> : loadingRevision ? <LoadingStatus>Loading code graph…</LoadingStatus>
          : <Note>{repo?.status === 'ready' ? 'Graph data unavailable.' : 'Import or select a repository to explore its graph.'}</Note>}
      </section>
      {sash(0)}
      <section className="surface pane" ref={sourcePane} aria-labelledby="source-heading">
        <header className="pane-header"><FileCode2 size={17} /><h2 id="source-heading" ref={sourceHeading} tabIndex={-1}>Source</h2>
          {files.length > 0 && (
            <Select
              size="sm"
              ariaLabel="Open file"
              className="pane-file-select"
              monospace
              searchable={files.length > 6}
              searchPlaceholder="Filter files…"
              minMenuWidth={260}
              placeholder="Choose file"
              value={location?.file_path || ''}
              onChange={filePath => {
                if (filePath) onLocation({ file_path: filePath, start_line: 1, end_line: 1 })
              }}
              options={[
                ...(location && !files.includes(location.file_path)
                  ? [{ value: location.file_path, label: location.file_path }]
                  : []),
                ...files.map(file => ({ value: file, label: file })),
              ]}
            />
          )}
        </header>
        <div className="editor-pane"><Suspense fallback={<LoadingStatus>Loading code editor…</LoadingStatus>}>
          <SourceEditor location={location} repositoryPath={repositoryPath} revision={workspace?.commit_sha || revision} theme={theme} />
        </Suspense></div>
      </section>
      {sash(1)}
      <section className="surface pane chat-pane">
        <header className="pane-header"><MessageSquareText size={17} /><h2>Evidence chat</h2><ShieldCheck size={17} className="chat-shield" /></header>
        <div className="chat-transcript" ref={transcript}>
          {!turns.length && <div className="pane-empty"><Braces size={30} /><h3>Ask about the code</h3>
            <p>Answers stream with citations you can open in the source pane.</p></div>}
          {turns.map((turn, index) => <article className="chat-turn" key={index}>
            <p className="user-message">{turn.question}</p>
            {!turn.answer && !turn.error && !turn.finished
              ? <LoadingStatus>{turn.evidenceFound ? 'Writing answer…' : 'Looking for evidence…'}</LoadingStatus>
              : <ChatAnswer turn={turn} onLocation={onLocation} />}
            {turn.finished && <span className="sr-only" role="status">Answer complete</span>}
            {turn.error && <Note error>{turn.error}</Note>}
            {turn.reviewing && !turn.error && <LoadingStatus>Checking claims against sources…</LoadingStatus>}
            {turn.error && !pending && index === turns.length - 1 &&
              <Button variant="secondary" onClick={() => void ask(turn.question)}>Retry answer</Button>}
            {!turn.verification?.insufficient_evidence && turn.verification?.claims.some(
              claim => claim.status === 'INSUFFICIENT_EVIDENCE' && !claim.citations.length,
            ) && <small className="unverified-note">Some details have no source citation.</small>}
          </article>)}
        </div>
        <form className="chat-compose" onSubmit={event => {
          event.preventDefault()
          void ask(question.trim())
        }}>
          <textarea maxLength={4000} rows={2} value={question} onChange={event => setQuestion(event.target.value)}
            placeholder="Ask a question about this commit…" aria-label="Question"
            onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit() } }} />
          {pending ? <Button aria-label="Stop answer" onClick={() => controller.current?.abort()}><CircleStop size={17} /></Button>
            : <Button type="submit" aria-label="Send question" disabled={!question.trim() || !workspace}><Send size={17} /></Button>}
        </form>
      </section>
    </div>
  </>
}
