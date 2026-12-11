import { useCallback, useEffect, useMemo, useState } from 'react'
import { BarChart3, BookOpen, ChartNoAxesCombined, FlaskConical, GitPullRequest, Upload } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Button, Card, Note, ProgressBar, Select } from '../components/ui/primitives'
import { api, errorText, json, url } from '../lib/api'
import type { Impact, Location, Plan, Repository, Run, Workspace } from '../lib/types'

const tabs = [
  { key: 'impact', label: 'Impact simulator', icon: GitPullRequest },
  { key: 'onboarding', label: 'Onboarding', icon: BookOpen },
  { key: 'evaluation', label: 'RAG evaluation', icon: BarChart3 },
] as const
const actions = [
  ['MODIFY_PARAMETERS', 'Modify parameters'], ['DELETE_SYMBOL', 'Delete symbol'], ['RENAME_SYMBOL', 'Rename symbol'],
  ['CHANGE_RETURN_TYPE', 'Change return type'], ['REMOVE_DEPENDENCY', 'Remove dependency'],
]
const metrics = [
  ['retrieval_precision', 'Retrieval precision'], ['retrieval_recall', 'Retrieval recall'],
  ['citation_accuracy', 'Citation accuracy'], ['impact_f1', 'Impact F1'],
  ['unsupported_claim_rate', 'Unsupported claim rate'], ['latency_ms', 'Mean latency (ms)'],
  ['tokens', 'Mean tokens'],
]
const modeNames: Record<string, string> = {
  bm25: 'BM25', vector: 'Vector RAG', graph: 'Graph RAG', temporal_runtime: 'Temporal + runtime',
}

function Evaluation() {
  const [runs, setRuns] = useState<Run[]>([])
  const [selected, setSelected] = useState('')
  const [metric, setMetric] = useState('retrieval_recall')
  const [generation, setGeneration] = useState('off')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const reload = useCallback(async () => {
    try {
      const values = await api<Run[]>('/api/evaluation/runs')
      setRuns(values)
      setSelected(previous => previous || values[0]?.id || '')
    } catch (cause) { setError(errorText(cause)) }
  }, [])
  const running = runs.some(run => run.status === 'queued' || run.status === 'running')
  useEffect(() => { void reload() }, [reload])
  useEffect(() => {
    if (!running) return
    const timer = window.setInterval(() => { void reload() }, 2300)
    return () => window.clearInterval(timer)
  }, [reload, running])
  const run = runs.find(item => item.id === selected)
  const percent = metric !== 'latency_ms' && metric !== 'tokens'
  const values = run?.modes?.map(item => ({
    name: modeNames[item.mode] || item.mode,
    value: item.metrics[metric] == null ? null : Number((item.metrics[metric]! * (percent ? 100 : 1)).toFixed(2)),
    runtime: item.runtime_questions,
  })) ?? []
  async function start() {
    setBusy(true)
    setError('')
    try {
      const started = await api<Run>('/api/evaluation/run', json({ generation }))
      setRuns(previous => [started, ...previous.filter(value => value.id !== started.id)])
      setSelected(started.id)
    } catch (cause) { setError(errorText(cause)) }
    finally { setBusy(false) }
  }
  return <Card className="data-card">
    <div className="card-heading"><div><h2><ChartNoAxesCombined size={20} />RAG evaluation</h2>
      <p>35 reviewed questions against pinned ItsDangerous and MarkupSafe releases.</p></div></div>
    <div className="toolbar"><label className="field"><span>Run mode</span>
      <Select
        ariaLabel="Run mode"
        value={generation}
        onChange={setGeneration}
        options={[
          { value: 'off', label: 'Retrieval only' },
          { value: 'llm', label: 'Retrieval and LLM answers' },
        ]}
      />
    </label><Button onClick={() => void start()} disabled={busy || running} aria-busy={busy || running}>
      {!busy && !running && <FlaskConical size={17} />}{busy ? 'Starting benchmark…' : running ? 'Benchmark in progress…' : 'Run benchmark'}
    </Button></div>
    {error && <Note error>{error}</Note>}
    {runs.length > 0 && <div className="toolbar separated">
      <label className="field"><span>Result</span>
        <Select
          ariaLabel="Benchmark result"
          value={selected}
          onChange={setSelected}
          minMenuWidth={240}
          options={runs.map(item => ({
            value: item.id,
            label: `${new Date(item.created_at).toLocaleString()} · ${item.status}`,
          }))}
        />
      </label>
      <label className="field"><span>Metric</span>
        <Select
          ariaLabel="Metric"
          value={metric}
          onChange={setMetric}
          options={metrics.map(([key, name]) => ({ value: key, label: name }))}
        />
      </label>
    </div>}
    {run?.error && <Note error>{run.error}</Note>}
    {run && (run.status === 'queued' || run.status === 'running') && <div className="import-progress">
      <div><span>{run.status === 'queued' ? 'Benchmark queued' : 'Evaluating pinned commits'}</span>
        <strong>{run.completed_questions} / {run.total_questions}</strong></div>
      <ProgressBar label="Benchmark progress" value={run.completed_questions} max={run.total_questions || 35} />
    </div>}
    {run?.status === 'completed' && (values.some(item => item.value != null) ? <>
      <div className="benchmark-chart" role="img" aria-label={'Comparison of ' + metrics.find(([key]) => key === metric)?.[1]}>
        <ResponsiveContainer width="100%" height="100%"><BarChart data={values} margin={{ top: 12, right: 15, left: 7, bottom: 5 }}>
          <CartesianGrid stroke="hsl(var(--border))" vertical={false} strokeDasharray="4 4" />
          <XAxis dataKey="name" stroke="hsl(var(--muted))" tickLine={false} fontSize={12} />
          <YAxis stroke="hsl(var(--muted))" tickLine={false} domain={percent ? [0, 100] : [0, 'auto']} unit={percent ? '%' : ''} fontSize={12} />
          <Tooltip cursor={{ fill: 'hsl(var(--border))' }} contentStyle={{ background: 'hsl(var(--card))', color: 'hsl(var(--foreground))', borderColor: 'hsl(var(--border))' }} />
          <Bar dataKey="value" name={metrics.find(([key]) => key === metric)?.[1]} fill="hsl(var(--primary))" radius={[2, 2, 0, 0]} />
        </BarChart></ResponsiveContainer>
      </div>
      <div className="table-scroll"><table><thead><tr><th>Retrieval mode</th><th>Value</th><th>Questions with runtime evidence</th></tr></thead>
        <tbody>{values.map(item => <tr key={item.name}><td>{item.name}</td><td>{item.value == null ? 'Unavailable' : item.value + (percent ? '%' : '')}</td>
          <td>{item.runtime}</td></tr>)}</tbody></table></div>
    </> : <Note>This metric needs a run with LLM answers and applicable gold labels.</Note>)}
    {!runs.length && <Note>Completed runs will appear here after you run the benchmark.</Note>}
  </Card>
}

export default function Lab({ repo, workspace, repositoryPath, openFile, onImpact, onCoverage }: {
  repo?: Repository; workspace?: Workspace; repositoryPath: string; openFile: (location: Location, sha?: string) => void
  onImpact: (result: Impact) => void; onCoverage: () => void
}) {
  const [tab, setTab] = useState<typeof tabs[number]['key']>('impact')
  const [target, setTarget] = useState('')
  const [action, setAction] = useState('MODIFY_PARAMETERS')
  const [dependency, setDependency] = useState('')
  const [impact, setImpact] = useState<Impact>()
  const [role, setRole] = useState('backend')
  const [plan, setPlan] = useState<Plan>()
  const [answers, setAnswers] = useState<Record<number, string>>({})
  const [file, setFile] = useState<File>()
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState<'impact' | 'coverage' | 'onboarding'>()
  const symbols = useMemo(() => workspace?.nodes.filter(item => item.type !== 'FILE') ?? [], [workspace])
  const dependencies = workspace?.edges.filter(edge => edge.source === target && ['CALLS', 'IMPORTS', 'INHERITS'].includes(edge.type)) ?? []

  async function task(action: NonNullable<typeof busy>, work: () => Promise<void>) {
    if (busy) return
    setBusy(action)
    setError('')
    setMessage('')
    try { await work() }
    catch (cause) { setError(errorText(cause)) }
    finally { setBusy(undefined) }
  }
  async function simulate(event: React.FormEvent) {
    event.preventDefault()
    if (!repo || !workspace) return
    setImpact(undefined)
    await task('impact', async () => setImpact(await api<Impact>('/api/impact/analyze', json({
      repository_id: repo.id, commit_sha: workspace.commit_sha, target_symbol_id: target, action,
      dependency_target_id: action === 'REMOVE_DEPENDENCY' ? dependency : undefined,
    }))))
  }
  async function onboard(event: React.FormEvent) {
    event.preventDefault()
    if (!workspace) return
    setPlan(undefined)
    setAnswers({})
    await task('onboarding', async () => setPlan(await api<Plan>(url(repositoryPath + '/onboarding', { ref: workspace.commit_sha, role }))))
  }
  async function upload(event: React.FormEvent) {
    event.preventDefault()
    if (!workspace || !repo || !file) return
    await task('coverage', async () => {
      await api(url('/api/runtime/import', { repository_id: repo.id, ref: workspace.commit_sha }), {
        method: 'POST', headers: { 'Content-Type': file.name.toLowerCase().endsWith('.xml') ? 'application/xml' : 'application/json' },
        body: file,
      })
      setMessage('Coverage stored for ' + workspace.commit_sha.slice(0, 8) + '.')
      onCoverage()
    })
  }

  return <>
    <div className="page-title"><div><h1>Developer Lab</h1><p>Simulate changes, guide onboarding, and measure answer quality.</p></div></div>
    <div className="lab-tabs" role="tablist" aria-label="Lab tools">{tabs.map(({ key, label, icon: Icon }) =>
      <button key={key} role="tab" aria-selected={tab === key} className={tab === key ? 'selected' : ''}
        onClick={() => { setTab(key); setError(''); setMessage('') }}><Icon size={17} />{label}</button>,
    )}</div>
    {error && <Note error>{error}</Note>}
    {message && <Note>{message}</Note>}
    {tab === 'evaluation' && <Evaluation />}
    {tab === 'impact' && <>
      <Card className="data-card">
        <div className="card-heading"><div><h2><GitPullRequest size={19} />What-if change</h2><p>Estimate which symbols, endpoints, and tests a change could affect.</p></div></div>
        <form className="toolbar lab-form" onSubmit={event => void simulate(event)}>
          <label className="field symbol-field"><span>Symbol</span><input required list="impact-symbols" value={target}
            placeholder="Find a symbol…" onChange={event => { setTarget(event.target.value); setDependency('') }} />
          <datalist id="impact-symbols">{symbols.map(item => <option value={item.id} key={item.id}>{item.file_path}</option>)}</datalist></label>
          <label className="field"><span>Change</span>
            <Select
              ariaLabel="Change"
              value={action}
              onChange={setAction}
              options={actions.map(([value, label]) => ({ value, label }))}
            />
          </label>
          {action === 'REMOVE_DEPENDENCY' && <label className="field"><span>Dependency</span>
            <Select
              ariaLabel="Dependency"
              value={dependency}
              onChange={setDependency}
              required
              searchable={dependencies.length > 6}
              searchPlaceholder="Filter dependencies…"
              placeholder="Choose dependency"
              minMenuWidth={260}
              options={[...new Set(dependencies.map(edge => edge.target))].map(id => ({
                value: id,
                label: id,
              }))}
            />
          </label>}
          <Button type="submit" disabled={!workspace || Boolean(busy) || !symbols.some(symbol => symbol.id === target)
            || (action === 'REMOVE_DEPENDENCY' && !dependency)} aria-busy={busy === 'impact'}>{busy === 'impact' ? 'Simulating…' : 'Simulate change'}</Button>
        </form>
        {impact && <div className="impact-result">
          <div className="section-heading"><h3>Impact results</h3><span className="pill warning">{impact.risk_level}</span>
            <Button variant="secondary" onClick={() => onImpact(impact)}>Show on graph</Button></div>
          <div className="result-counts"><span>{impact.directly_affected.length} direct</span><span>{impact.transitively_affected.length} transitive</span>
            <span>{impact.impacted_endpoints.length} endpoints</span><span>{impact.relevant_tests.length} tests</span></div>
          {impact.risk_factors.map(item => <Note key={item.code}>{item.description}</Note>)}
          <div className="compact-list">{[...impact.directly_affected, ...impact.transitively_affected].slice(0, 30).map(item =>
            <button key={item.symbol_id} disabled={!item.file_path} className="text-link" onClick={() => openFile(item)}>{item.symbol_id}</button>,
          )}</div>
        </div>}
      </Card>
      <Card className="data-card separated">
        <div className="card-heading"><div><h2><Upload size={18} />Runtime coverage</h2><p>Attach a coverage XML or line-level JSON artifact to this commit.</p></div></div>
        <form className="toolbar" onSubmit={event => void upload(event)}>
          <input aria-label="Coverage artifact" type="file" accept=".xml,.json,application/xml,application/json"
            onChange={event => setFile(event.target.files?.[0])} />
          <Button variant="secondary" type="submit" disabled={!file || !workspace || Boolean(busy)}
            aria-busy={busy === 'coverage'}>{busy === 'coverage' ? 'Importing evidence…' : 'Import evidence'}</Button>
        </form>
      </Card>
    </>}
    {tab === 'onboarding' && <Card className="data-card">
      <div className="card-heading"><div><h2><BookOpen size={19} />Create a reading path</h2><p>Build a role-specific walkthrough and quiz from the selected commit.</p></div></div>
      <form className="toolbar" onSubmit={event => void onboard(event)}>
        <label className="field"><span>Role</span>
          <Select
            ariaLabel="Role"
            value={role}
            onChange={setRole}
            options={[
              { value: 'backend', label: 'Backend developer' },
              { value: 'testing', label: 'Test engineer' },
              { value: 'reviewer', label: 'Code reviewer' },
            ]}
          />
        </label><Button type="submit" disabled={!workspace || Boolean(busy)}
          aria-busy={busy === 'onboarding'}>{busy === 'onboarding' ? 'Generating path…' : 'Generate path'}</Button>
      </form>
      {plan && <div className="onboarding">
        <h3>Reading order</h3><ol>{plan.reading_order.map(step => <li key={step.symbol_id}>
          <button className="text-link" onClick={() => openFile(step)}>{step.symbol_id}</button><small>{step.reason}</small>
        </li>)}</ol>
        {!plan.reading_order.length && <Note>No Python definitions are indexed in this commit.</Note>}
        <h3>Architecture walkthrough</h3><ul>{plan.walkthrough.map((item, index) =>
          <li key={index}><code>{item.source_file}</code> imports <code>{item.target}</code></li>,
        )}</ul>
        {!plan.walkthrough.length && <Note>No internal imports from these reading steps.</Note>}
        {plan.quiz.length > 0 && <h3>Repository quiz</h3>}
        {plan.quiz.map((question, index) => <fieldset key={index}><legend>{question.question}</legend>
          {question.choices.map(choice => <label key={choice}><input type="radio" name={'quiz-' + index}
            checked={answers[index] === choice} onChange={() => setAnswers(previous => ({ ...previous, [index]: choice }))} />{choice}</label>)}
          {answers[index] && <p>{answers[index] === question.answer ? 'Correct.' : 'Check the defining source.'}
            <button className="text-link" onClick={() => openFile(question.evidence)}>Open evidence</button></p>}
        </fieldset>)}
      </div>}
    </Card>}
  </>
}
