import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import cytoscape, { type Core, type ElementDefinition } from 'cytoscape'
import { ChevronDown, Focus, GitFork, Search } from 'lucide-react'
import type { Edge, Node } from '../lib/types'
import { graphView, type Direction } from '../lib/graphView'
import { Button, Note, Select } from './ui/primitives'

type Line = 'solid' | 'dashed' | 'dotted'
const relationships: Record<string, { label: string; light: string; dark: string; line: Line }> = {
  CALLS: { label: 'Calls', light: '#187452', dark: '#77d6ac', line: 'solid' },
  RENDERS: { label: 'Renders', light: '#67468f', dark: '#d8b7ff', line: 'solid' },
  IMPORTS: { label: 'Imports', light: '#225f9e', dark: '#91bdff', line: 'dashed' },
  INHERITS: { label: 'Inherits', light: '#975716', dark: '#ffbd77', line: 'dotted' },
  TESTS: { label: 'Tests', light: '#206674', dark: '#99dce6', line: 'dotted' },
  ADDED: { label: 'Added', light: '#187452', dark: '#77d6ac', line: 'solid' },
  REMOVED: { label: 'Removed', light: '#a83241', dark: '#ff9ba2', line: 'dashed' },
}

const nodeKinds = {
  MODULE: { label: 'Module', shape: 'round-rectangle', light: '#3573ad', dark: '#90b9ef' },
  CLASS: { label: 'Class', shape: 'diamond', light: '#92601d', dark: '#e6b373' },
  FUNCTION: { label: 'Function', shape: 'ellipse', light: '#287454', dark: '#8cc9a7' },
  METHOD: { label: 'Method', shape: 'triangle', light: '#286779', dark: '#9bd6df' },
  FILE: { label: 'File', shape: 'rectangle', light: '#606b86', dark: '#bdc7e0' },
} as const

function relationship(kind: string) {
  return relationships[kind] ?? { label: kind.toLowerCase().replaceAll('_', ' '), light: '#52635a', dark: '#adbdb3', line: 'dotted' as const }
}

function nodeKind(kind: string) {
  return nodeKinds[kind as keyof typeof nodeKinds]
}
function nodeLabel(node: Node) {
  return node.route_path ? [...(node.route_methods ?? []), node.route_path].join(' ') : node.label
}
const initialKinds = new Set(['CALLS', 'IMPORTS', 'INHERITS', 'TESTS', 'RENDERS', 'ADDED', 'REMOVED'])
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
  const [direction, setDirection] = useState<Direction>('all')
  const [depth, setDepth] = useState(1)
  const [excluded, setExcluded] = useState<Set<string>>(new Set())
  const [included, setIncluded] = useState<Set<string>>(new Set())
  const [relOpen, setRelOpen] = useState(false)
  const [relCoords, setRelCoords] = useState<{ top: number; left: number }>({ top: 0, left: 0 })
  const relTriggerRef = useRef<HTMLButtonElement>(null)
  const relMenuRef = useRef<HTMLDivElement>(null)
  const kindList = useMemo(() => [...new Set(edges.map(edge => edge.type))].sort(), [edges])
  const visibleEdges = useMemo(() => edges.filter(edge =>
    included.has(edge.type) || (initialKinds.has(edge.type) && !excluded.has(edge.type)),
  ), [edges, excluded, included])
  const byId = useMemo(() => new Map(nodes.map(node => [node.id, node])), [nodes])
  const selectedNode = byId.get(active)
  const coverageLabel = selectedNode?.coverage_status === 'UNMEASURED' ? 'coverage unmeasured'
    : selectedNode?.runtime_status?.replaceAll('_', ' ').toLowerCase()
  const matching = query.trim() ? nodes.filter(node =>
    node.type !== 'FILE' && [node.id, node.label, node.route_path].join(' ').toLowerCase().includes(query.trim().toLowerCase()),
  ).slice(0, 20) : []

  const view = useMemo(() => graphView(nodes, visibleEdges, active, direction, [...direct, ...transitive], depth),
    [nodes, visibleEdges, active, direction, direct, transitive, depth])
  const drawnKinds = [...new Set(view.ids.map(id => byId.get(id)!.type))]
  const drawnRelationships = [...new Set(view.edges.map(edge => edge.type))]
  const tone = light ? 'light' : 'dark'
  const elements = useMemo(() => {
    const directIds = new Set(direct)
    const transitiveIds = new Set(transitive)
    const result: ElementDefinition[] = view.ids.map(id => {
      const node = byId.get(id)!
      return { data: {
        id, label: nodeLabel(node),
        type: node.type, hop: view.distance.get(id) ?? 0,
        coverage: node.coverage_status === 'UNMEASURED' ? '' : node.runtime_status || '',
        impact: directIds.has(id) ? 'direct' : transitiveIds.has(id) ? 'transitive' : 'none',
      } }
    })
    view.edges.forEach((edge, index) => {
      const style = relationship(edge.type)
      result.push({ data: { id: '$edge:' + index, source: edge.source, target: edge.target,
        color: style[tone], line: style.line, relationship: style.label } })
    })
    return result
  }, [view, direct, transitive, byId, tone])
  const lut = useRef(byId)
  lut.current = byId

  useEffect(() => {
    if (!container.current) return
    const instance = cytoscape({
      container: container.current, minZoom: 0.15, maxZoom: 3,
      selectionType: 'single', wheelSensitivity: 0.22,
      style: [
        { selector: 'node', style: {
          'background-color': nodeKinds.FUNCTION[tone], width: 29, height: 29,
          label: 'data(label)', 'font-size': 14, 'font-weight': 600, color: light ? '#17251e' : '#f0f6f1',
          'text-valign': 'bottom', 'text-margin-y': 5, 'text-max-width': '120px', 'text-wrap': 'ellipsis',
          'text-background-color': light ? '#e3ebd7' : '#25392e', 'text-background-opacity': 1, 'text-background-padding': '2px',
          'border-width': 1, 'border-color': light ? '#20362a' : '#d4e2da',
        } },
        ...Object.entries(nodeKinds).map(([type, appearance]) => ({
          selector: `node[type="${type}"]`, style: { shape: appearance.shape, 'background-color': appearance[tone] },
        })),
        { selector: 'node[coverage="RUNTIME_CONFIRMED"]', style: { 'border-color': '#55e0aa', 'border-width': 3 } },
        { selector: 'node[coverage="STATIC_ONLY_UNCOVERED"]', style: { 'border-color': '#8894a8', 'border-style': 'dashed' } },
        { selector: 'node[impact="direct"]', style: { 'background-color': '#ed627a', 'border-color': '#ffc1c9' } },
        { selector: 'node[impact="transitive"]', style: { 'background-color': '#dda151', 'border-color': '#ffd9a6' } },
        { selector: 'edge', style: {
          width: 2, 'line-color': 'data(color)', 'target-arrow-color': 'data(color)', 'target-arrow-shape': 'triangle',
          'arrow-scale': 1.2, 'curve-style': 'bezier', opacity: .9,
        } },
        { selector: 'edge[line="dashed"]', style: { 'line-style': 'dashed', 'line-dash-pattern': [7, 4] } },
        { selector: 'edge[line="dotted"]', style: { 'line-style': 'dotted' } },
        { selector: 'edge:selected', style: { width: 3, label: 'data(relationship)', 'font-size': 12,
          color: light ? '#17251e' : '#f0f6f1', 'text-background-color': light ? '#e3ebd7' : '#25392e',
          'text-background-opacity': 1, 'text-background-padding': '3px', 'z-index': 5 } },
        { selector: '.graph-muted', style: { opacity: .16 } },
        { selector: '.focused-node', style: { 'border-color': light ? '#1e4f3e' : '#c6ebd3', 'border-width': 3, 'font-weight': 700 } },
      ],
      layout: { name: 'preset' },
    })
    instance.on('tap', 'node', event => {
      const id = event.target.id()
      setActive(id)
      const node = lut.current.get(id)
      if (node) callback.current?.(node)
    })
    instance.on('mouseover', 'node', event => {
      instance.elements().difference(event.target.closedNeighborhood()).addClass('graph-muted')
    })
    instance.on('mouseout', 'node', () => instance.elements().removeClass('graph-muted'))
    graph.current = instance
    const stage = container.current
    let width = stage.clientWidth
    let height = stage.clientHeight
    const watcher = new ResizeObserver(() => {
      const nextWidth = stage.clientWidth
      const nextHeight = stage.clientHeight
      if (!nextWidth || !nextHeight || (nextWidth === width && nextHeight === height)) return
      instance.resize()
      instance.panBy({ x: (nextWidth - width) / 2, y: (nextHeight - height) / 2 })
      width = nextWidth
      height = nextHeight
    })
    watcher.observe(stage)
    return () => { watcher.disconnect(); instance.destroy(); graph.current = undefined }
  }, [light, tone])

  useEffect(() => {
    const instance = graph.current
    if (!instance) return
    instance.batch(() => {
      instance.elements().remove()
      instance.add(elements)
    })
    const node = instance.getElementById(active)
    if (node.nonempty()) node.addClass('focused-node')
    instance.layout(node.nonempty()
      ? { name: 'concentric', concentric: item => 2 - Number(item.data('hop')), levelWidth: () => 1,
          minNodeSpacing: 30, nodeDimensionsIncludeLabels: true, padding: 22 }
      : { name: 'grid', avoidOverlap: true, nodeDimensionsIncludeLabels: true, padding: 22 }).run()
    if (instance.zoom() > 1.1) {
      instance.zoom(1.1)
      instance.center()
    }
  }, [elements, active, light])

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

  function updateRelPosition() {
    const trigger = relTriggerRef.current
    if (!trigger) return
    const rect = trigger.getBoundingClientRect()
    const menuWidth = 175
    const left = Math.max(8, Math.min(rect.right - menuWidth, window.innerWidth - menuWidth - 8))
    setRelCoords({ top: rect.bottom + 6, left })
  }

  useLayoutEffect(() => {
    if (relOpen) updateRelPosition()
  }, [relOpen])

  useEffect(() => {
    if (!relOpen) return
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as globalThis.Node | null
      if (relTriggerRef.current?.contains(target) || relMenuRef.current?.contains(target)) return
      setRelOpen(false)
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setRelOpen(false)
        relTriggerRef.current?.focus()
      }
    }
    const onViewportChange = () => updateRelPosition()
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    window.addEventListener('resize', onViewportChange)
    window.addEventListener('scroll', onViewportChange, true)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('resize', onViewportChange)
      window.removeEventListener('scroll', onViewportChange, true)
    }
  }, [relOpen])

  return <div className="graph-panel">
    <div className="graph-controls">
      <div className="graph-search"><Search size={15} /><input aria-label="Find graph node" value={query} placeholder="Find node…"
        onChange={event => setQuery(event.target.value)} /></div>
      <Button variant="ghost" className="icon-button" title="Fit graph to pane" aria-label="Fit graph to pane" onClick={() => graph.current?.fit(undefined, 28)}><Focus size={17} /></Button>
    </div>
    {query.trim() && <div className="graph-matches">{matching.length ? matching.map(node => <button key={node.id}
      onClick={() => { setActive(node.id); setQuery(''); onNode?.(node) }}>{node.route_path ? nodeLabel(node) : node.id}</button>) : <Note>No matching nodes.</Note>}</div>}
    <div className="graph-filter">
      <GitFork size={15} />
      <Select
        size="sm"
        ariaLabel="Dependency direction"
        value={direction}
        onChange={value => setDirection(value as Direction)}
        minMenuWidth={155}
        options={[
          { value: 'all', label: 'Both directions' },
          { value: 'upstream', label: 'Incoming only' },
          { value: 'downstream', label: 'Outgoing only' },
        ]}
      />
      {selectedNode && (
        <Select
          size="sm"
          ariaLabel="Connection depth"
          value={String(depth)}
          onChange={value => setDepth(Number(value))}
          minMenuWidth={145}
          options={[
            { value: '1', label: 'Direct only' },
            { value: '2', label: 'Up to 2 hops' },
          ]}
        />
      )}
      {selectedNode && <Button variant="ghost" onClick={() => setActive('')}>Reset focus</Button>}
      <div className="filter-dropdown">
        <button
          ref={relTriggerRef}
          type="button"
          className="filter-dropdown-trigger"
          aria-haspopup="true"
          aria-expanded={relOpen}
          onClick={() => setRelOpen(prev => !prev)}
        >
          <span>Relationships</span>
          <ChevronDown size={13} aria-hidden="true" />
        </button>
        {relOpen && createPortal(
          <div
            ref={relMenuRef}
            className="filter-menu"
            style={{ top: relCoords.top, left: relCoords.left }}
          >
            {kindList.map(kind => (
              <label key={kind}>
                <input
                  type="checkbox"
                  checked={included.has(kind) || (initialKinds.has(kind) && !excluded.has(kind))}
                  onChange={event => toggle(kind, event.target.checked)}
                />
                <span>{relationship(kind).label}</span>
              </label>
            ))}
          </div>,
          document.body,
        )}
      </div>
    </div>
    <div className="graph-key" aria-label="Graph legend">
      {drawnKinds.map(kind => {
        const style = nodeKind(kind)
        return <span key={kind}><i className="graph-key-node" data-shape={style?.shape}
          style={{ backgroundColor: style?.[tone] ?? nodeKinds.FUNCTION[tone] }} aria-hidden="true" />{style?.label ?? kind.toLowerCase()}</span>
      })}
      {drawnRelationships.map(kind => {
        const style = relationship(kind)
        return <span key={kind}><i className="graph-key-edge" style={{ color: style[tone], borderTopStyle: style.line }} aria-hidden="true" />{style.label}</span>
      })}
    </div>
    <div className="graph-stage" ref={container} aria-label="Interactive dependency graph" />
    <div className="graph-footer"><span>{view.label} · {view.ids.length} nodes · {view.edges.length} links shown</span>
      {coverageLabel && <span className={'pill ' + (selectedNode?.runtime_status === 'RUNTIME_CONFIRMED' ? 'healthy' : '')}>
        {coverageLabel}</span>}
      {!selectedNode && <span>Pick a node to focus</span>}</div>
  </div>
}
