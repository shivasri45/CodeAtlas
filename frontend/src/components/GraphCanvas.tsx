import { useEffect, useMemo, useRef, useState } from 'react'
import cytoscape, { type Core, type ElementDefinition } from 'cytoscape'
import { Focus, GitFork, Search } from 'lucide-react'
import type { Edge, Node } from '../lib/types'
import { Button, Note } from './ui/primitives'

const color: Record<string, string> = {
  CALLS: '#8b79f1', IMPORTS: '#4aaec9', INHERITS: '#f3a960', TESTS: '#58c999',
  DEFINES: '#535f79', CONTAINS: '#535f79', CO_CHANGED: '#d38be7', ADDED: '#4ac997', REMOVED: '#e77b87',
}
const initialKinds = new Set(['CALLS', 'IMPORTS', 'INHERITS', 'TESTS', 'ADDED', 'REMOVED'])
const limit = 350
const noImpact: string[] = []

export default function GraphCanvas({ nodes, edges, onNode, direct = noImpact, transitive = noImpact, light = false }: {
  nodes: Node[]; edges: Edge[]; onNode?: (node: Node) => void
  direct?: string[]; transitive?: string[]; light?: boolean
}) {
  const container = useRef<HTMLDivElement>(null)
  const graph = useRef<Core>()
  const callback = useRef(onNode)
  callback.current = onNode
  const [query, setQuery] = useState('')
  const [active, setActive] = useState('')
  const [direction, setDirection] = useState<'all' | 'upstream' | 'downstream'>('all')
  const [excluded, setExcluded] = useState<Set<string>>(new Set())
  const [included, setIncluded] = useState<Set<string>>(new Set())
  const kindList = useMemo(() => [...new Set(edges.map(edge => edge.type))].sort(), [edges])
  const visibleEdges = useMemo(() => edges.filter(edge =>
    included.has(edge.type) || (initialKinds.has(edge.type) && !excluded.has(edge.type)),
  ), [edges, excluded, included])
  const byId = useMemo(() => new Map(nodes.map(node => [node.id, node])), [nodes])
  const selectedNode = byId.get(active)
  const coverageLabel = selectedNode?.coverage_status === 'UNMEASURED' ? 'coverage unmeasured'
    : selectedNode?.runtime_status?.replaceAll('_', ' ').toLowerCase()
  const matching = query.trim() ? nodes.filter(node =>
    node.type !== 'FILE' && (node.id + ' ' + node.label).toLowerCase().includes(query.trim().toLowerCase()),
  ).slice(0, 20) : []

  const elements = useMemo(() => {
    const eligible = nodes.filter(node => node.type !== 'FILE')
    const order = new Set<string>()
    if (active && byId.has(active)) {
      order.add(active)
      for (const edge of visibleEdges) {
        if (edge.source === active) order.add(edge.target)
        if (edge.target === active) order.add(edge.source)
      }
    }
    for (const id of [...direct, ...transitive]) order.add(id)
    for (const node of eligible) order.add(node.id)
    const selected = [...order].filter(id => byId.has(id)).slice(0, limit)
    const subset = new Set(selected)
    const directIds = new Set(direct)
    const transitiveIds = new Set(transitive)
    const result: ElementDefinition[] = selected.map(id => {
      const node = byId.get(id)!
      return { data: {
        id, label: node.label, type: node.type,
        coverage: node.coverage_status === 'UNMEASURED' ? '' : node.runtime_status || '',
        impact: directIds.has(id) ? 'direct' : transitiveIds.has(id) ? 'transitive' : 'none',
      } }
    })
    visibleEdges.forEach((edge, index) => {
      if (subset.has(edge.source) && subset.has(edge.target)) {
        result.push({ data: { id: '$edge:' + index, source: edge.source, target: edge.target,
          color: color[edge.type] || '#7c88a5', type: edge.type } })
      }
    })
    return result
  }, [nodes, active, visibleEdges, direct, transitive, byId])
  const layoutElements = useRef(elements)
  const lut = useRef(byId)
  lut.current = byId

  useEffect(() => {
    if (!container.current) return
    const instance = cytoscape({
      container: container.current, elements: layoutElements.current, minZoom: 0.15, maxZoom: 3,
      selectionType: 'single', wheelSensitivity: 0.22,
      style: [
        { selector: 'node', style: {
          'background-color': '#7561e6', 'width': 22, 'height': 22,
          label: 'data(label)', 'font-size': 10, color: light ? '#202947' : '#d7dff4',
          'text-valign': 'bottom', 'text-margin-y': 5, 'text-max-width': '120px', 'text-wrap': 'ellipsis',
          'border-width': 1, 'border-color': '#a591fa',
        } },
        { selector: 'node[type="MODULE"]', style: { 'background-color': '#288ba2', 'border-color': '#5cd8e0', shape: 'round-rectangle' } },
        { selector: 'node[type="CLASS"]', style: { shape: 'hexagon', 'background-color': '#4161bb' } },
        { selector: 'node[coverage="RUNTIME_CONFIRMED"]', style: { 'border-color': '#55e0aa', 'border-width': 3 } },
        { selector: 'node[coverage="STATIC_ONLY_UNCOVERED"]', style: { 'border-color': '#8894a8', 'border-style': 'dashed' } },
        { selector: 'node[impact="direct"]', style: { 'background-color': '#ed627a', 'border-color': '#ffc1c9' } },
        { selector: 'node[impact="transitive"]', style: { 'background-color': '#dda151', 'border-color': '#ffd9a6' } },
        { selector: 'edge', style: {
          width: 1.1, 'line-color': 'data(color)', 'target-arrow-color': 'data(color)', 'target-arrow-shape': 'triangle',
          'curve-style': 'bezier', opacity: 0.62,
        } },
        { selector: '.muted-graph', style: { opacity: 0.24 } },
        { selector: '.focused-node', style: { 'border-color': '#56dcec', 'border-width': 3, 'font-weight': 700 } },
      ],
      layout: { name: layoutElements.current.length > 220 ? 'grid' : 'cose', animate: false, padding: 30 },
    })
    instance.on('tap', 'node', event => {
      const id = event.target.id()
      setActive(id)
      const node = lut.current.get(id)
      if (node) callback.current?.(node)
    })
    graph.current = instance
    const watcher = new ResizeObserver(() => instance.resize())
    watcher.observe(container.current)
    return () => { watcher.disconnect(); instance.destroy(); graph.current = undefined }
  }, [light])

  useEffect(() => {
    const instance = graph.current
    if (!instance) return
    const previous = new Map(instance.nodes().map(node => [node.id(), node.position()]))
    instance.batch(() => {
      instance.elements().remove()
      instance.add(elements)
      for (const node of instance.nodes()) {
        const position = previous.get(node.id())
        if (position) node.position(position)
      }
    })
    if (previous.size !== instance.nodes().length || instance.nodes().toArray().some(node => !previous.has(node.id()))) {
      instance.layout({ name: instance.nodes().length > 120 ? 'grid' : 'cose',
        animate: false, fit: true, padding: 34 }).run()
    }
    const node = instance.getElementById(active)
    if (node.empty()) return
    node.addClass('focused-node')
    if (direction !== 'all') {
      const related = direction === 'upstream' ? node.predecessors() : node.successors()
      instance.elements().difference(related.union(node)).addClass('muted-graph')
    }
  }, [elements, active, direction, light])

  function toggle(kind: string, selected: boolean) {
    setExcluded(previous => {
      const next = new Set(previous)
      if (selected) next.delete(kind)
      else next.add(kind)
      return next
    })
    setIncluded(previous => {
      const next = new Set(previous)
      if (selected) next.add(kind)
      else next.delete(kind)
      return next
    })
  }

  return <div className="graph-panel">
    <div className="graph-controls">
      <div className="graph-search"><Search size={15} /><input aria-label="Find graph node" value={query} placeholder="Find node…"
        onChange={event => setQuery(event.target.value)} /></div>
      <Button variant="ghost" className="icon-button" title="Fit graph to pane" aria-label="Fit graph to pane" onClick={() => graph.current?.fit(undefined, 28)}><Focus size={17} /></Button>
    </div>
    {query.trim() && <div className="graph-matches">{matching.length ? matching.map(node => <button key={node.id}
      onClick={() => { setActive(node.id); setQuery(''); onNode?.(node) }}>{node.id}</button>) : <Note>No matching nodes.</Note>}</div>}
    <div className="graph-filter">
      <GitFork size={15} />
      <select aria-label="Dependency direction" value={direction} onChange={event => setDirection(event.target.value as typeof direction)}>
        <option value="all">All directions</option><option value="upstream">Upstream</option><option value="downstream">Downstream</option>
      </select>
      <details><summary>Relationships</summary><div className="filter-menu">{kindList.map(kind => (
        <label key={kind}><input type="checkbox" checked={included.has(kind) || (initialKinds.has(kind) && !excluded.has(kind))}
          onChange={event => toggle(kind, event.target.checked)} />{kind}</label>
      ))}</div></details>
    </div>
    <div className="graph-stage" ref={container} aria-label="Interactive dependency graph" />
    <div className="graph-footer"><span>{elements.filter(element => !element.data.source).length} visible nodes</span>
      {coverageLabel && <span className={'pill ' + (selectedNode?.runtime_status === 'RUNTIME_CONFIRMED' ? 'healthy' : '')}>
        {coverageLabel}</span>}
      {nodes.length > limit && <span>Search to focus additional nodes</span>}</div>
  </div>
}
