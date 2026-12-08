import { useMemo, useState } from 'react'
import { ArrowLeftRight, GitCompareArrows, ListFilter, Plus, ShieldAlert, Trash2 } from 'lucide-react'
import GraphCanvas from '../components/GraphCanvas'
import { Button, Card, Note } from '../components/ui/primitives'
import { api, errorText, json } from '../lib/api'
import type { Comparison, Drift, Edge, Location, Node, Refs, Repository, Rule } from '../lib/types'

export default function TimeMachine({ repo, refs, openFile, theme }: {
  repo?: Repository; refs?: Refs; openFile: (location: Location, ref?: string) => void; theme: string
}) {
  const [base, setBase] = useState('')
  const [target, setTarget] = useState('')
  const [rules, setRules] = useState<Rule[]>([])
  const [comparison, setComparison] = useState<Comparison>()
  const [drift, setDrift] = useState<Drift>()
  const [filter, setFilter] = useState('ALL')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const baseRef = base || refs?.commits[1]?.sha || 'HEAD'
  const targetRef = target || refs?.head || 'HEAD'
  const changeOptions = Object.keys(comparison?.change_counts || {})

  async function compare(event: React.FormEvent) {
    event.preventDefault()
    if (!repo) return
    setBusy(true)
    setError('')
    setComparison(undefined)
    setDrift(undefined)
    setFilter('ALL')
    const refs = { repository_id: repo.id, base_ref: baseRef, target_ref: targetRef }
    try {
      const history = await api<Comparison>('/api/history/compare', json(refs))
      setComparison(history)
      setDrift(await api<Drift>('/api/architecture/rules', json({ ...refs, rules })))
    } catch (cause) {
      setError(errorText(cause))
    } finally { setBusy(false) }
  }

  const diagram = useMemo(() => {
    const nodes = new Map<string, Node>()
    const edges: Edge[] = []
    const added = new Set<string>()
    for (const kind of ['added', 'removed'] as const) {
      for (const edge of comparison?.dependency_deltas[kind] ?? []) {
        const source = edge.source_file
        const target = edge.external ? 'external:' + edge.target : edge.target
        const locations: [string, string][] = [[source, source], [target, edge.external ? '' : edge.target]]
        for (const [id, path] of locations) {
          nodes.set(id, { id, label: (path || edge.target).split('/').at(-1) || id, type: 'MODULE',
            file_path: path, start_line: 1, end_line: 1 })
          if (kind === 'added') added.add(id)
        }
        edges.push({ source, target, type: kind.toUpperCase() })
      }
    }
    return { nodes: [...nodes.values()], edges, added }
  }, [comparison])
  const violations = (['introduced', 'resolved', 'persisting'] as const).flatMap(status =>
    (drift?.[status] || []).map(item => ({ status, ...item })),
  )

  function refInput(name: string, value: string, set: (value: string) => void) {
    return <label className="field"><span>{name}</span><input required value={value} list="available-refs"
      placeholder="SHA, branch or tag" onChange={event => set(event.target.value)} /></label>
  }

  return <>
    <div className="page-title"><div><h1>Code Time Machine</h1><p>Compare revisions and find where architecture rules changed.</p></div></div>
    <form onSubmit={event => void compare(event)}>
      <Card className="data-card">
        <div className="card-heading"><div><h2><GitCompareArrows size={19} />Compare commits</h2><p>Choose two branches, tags, or exact SHAs.</p></div></div>
        <datalist id="available-refs">
          {refs?.branches.map(item => <option value={item.ref} key={item.ref}>{item.name}</option>)}
          {refs?.tags.map(item => <option value={item.ref} key={item.ref}>{item.name}</option>)}
          {refs?.commits.map(item => <option value={item.sha} key={item.sha}>{item.message}</option>)}
        </datalist>
        <div className="compare-form">
          {refInput('Base revision', baseRef, setBase)}
          <Button variant="secondary" title="Swap base and target" aria-label="Swap revisions" onClick={() => { setBase(targetRef); setTarget(baseRef) }}><ArrowLeftRight size={17} /></Button>
          {refInput('Target revision', targetRef, setTarget)}
          <Button type="submit" disabled={!repo || busy} aria-busy={busy}>{busy ? 'Comparing…' : 'Compare'}</Button>
        </div>
      </Card>
      <Card className="data-card separated">
        <div className="card-heading"><div><h2><ShieldAlert size={19} />Architecture rules</h2><p>Forbid imports between repository-relative path patterns.</p></div>
          <Button variant="secondary" onClick={() => setRules(values => [...values, { source_glob: '', forbid_import_glob: '' }])}><Plus size={16} />Add rule</Button></div>
        {!rules.length && <Note>Comparisons check for circular imports by default.</Note>}
        {rules.map((rule, index) => <div className="rule-row" key={index}>
          <label className="field"><span>Source glob</span><input required value={rule.source_glob} placeholder="api/**"
            onChange={event => setRules(items => items.map((item, id) => id === index ? { ...item, source_glob: event.target.value } : item))} /></label>
          <label className="field"><span>Forbidden import glob</span><input required value={rule.forbid_import_glob} placeholder="db/models/**"
            onChange={event => setRules(items => items.map((item, id) => id === index ? { ...item, forbid_import_glob: event.target.value } : item))} /></label>
          <Button variant="ghost" title="Remove rule" aria-label={'Remove rule ' + (index + 1)}
            onClick={() => setRules(items => items.filter((_, id) => id !== index))}><Trash2 size={17} /></Button>
        </div>)}
        {drift && <div className="table-scroll"><table><thead><tr><th>State</th><th>Violation</th><th>Dependency</th></tr></thead>
          <tbody>{violations.map((item, index) => <tr key={index}><td><span className={'pill ' + (item.status === 'introduced' ? 'warning' : '')}>{item.status}</span></td>
            <td>{item.kind.replaceAll('_', ' ').toLowerCase()}</td><td>{item.cycle?.join(' → ') || item.source_file + ' → ' + item.target_file}</td></tr>)}
            {!violations.length && <tr><td colSpan={3}>No violations in either revision.</td></tr>}</tbody></table>
          {!drift.comparison_complete && <Note>Cycle comparison reached its report limit.</Note>}</div>}
      </Card>
    </form>
    {error && <Note error>{error}</Note>}
    {comparison && <>
      <div className="section-heading"><h2>Structural diff</h2><span className="pill">{comparison.cache.cache_hits} cache hits · {comparison.cache.parsed_blobs} parsed</span></div>
      <div className="change-tabs" aria-label="Change category">
        {['ALL', ...changeOptions].map(kind => <Button key={kind} variant={filter === kind ? 'default' : 'secondary'} onClick={() => setFilter(kind)}>
          {kind === 'ALL' ? 'All changes' : kind.replaceAll('_', ' ').toLowerCase()}
          {kind !== 'ALL' && <span>{comparison.change_counts[kind]}</span>}
        </Button>)}
      </div>
      <Card className="table-scroll diff-table">
        <table><thead><tr><th><ListFilter size={14} />Change</th><th>Base symbol</th><th>Target symbol</th></tr></thead><tbody>
          {comparison.changes.filter(change => filter === 'ALL' || change.category === filter).map((change, index) => (
            <tr key={index}><td><span className="pill">{change.category.toLowerCase().replaceAll('_', ' ')}</span></td>
              {[change.before, change.after].map((entry, side) => <td key={side}>{entry
                ? <button title={entry.signature || entry.symbol_id} className="text-link"
                  onClick={() => openFile(entry, side === 0 ? comparison.base_sha : comparison.target_sha)}>{entry.symbol_id}</button>
                : '—'}</td>)}</tr>
          ))}
        </tbody></table>
        {!comparison.changes.some(change => filter === 'ALL' || change.category === filter) && <Note>No changes in this category.</Note>}
      </Card>
      <div className="overview-bottom separated">
        <Card className="data-card dependency-card"><div className="card-heading"><div><h2>Dependency evolution</h2>
          <p>{comparison.dependency_deltas.added.length} added · {comparison.dependency_deltas.removed.length} removed</p></div></div>
          {diagram.edges.length ? <GraphCanvas nodes={diagram.nodes} edges={diagram.edges}
            light={theme === 'light'}
            onNode={node => { if (node.file_path) openFile(node, diagram.added.has(node.id) ? comparison.target_sha : comparison.base_sha) }} />
            : <Note>No dependency changes.</Note>}
        </Card>
        <Card className="data-card">
          <div className="card-heading"><div><h2>Commit messages</h2><p>Repository history for each side.</p></div></div>
          {(['target_only', 'base_only'] as const).map(side => <div key={side} className="commit-list">
            <h3>{side === 'target_only' ? 'Target only' : 'Base only'}</h3>
            {comparison.commit_messages[side].map(item => <div key={item.sha}><code>{item.sha.slice(0, 8)}</code><p>{item.message}</p></div>)}
            {!comparison.commit_messages[side].length && <Note>No exclusive commits.</Note>}
          </div>)}
        </Card>
      </div>
    </>}
  </>
}
