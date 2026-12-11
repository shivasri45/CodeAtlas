import type { Edge, Node } from './types'

export type Direction = 'all' | 'upstream' | 'downstream'

export function graphView(nodes: Node[], edges: Edge[], active: string, direction: Direction, impact: string[], depth = 1) {
  const ids = new Set(nodes.map(node => node.id))
  const validEdges = edges.filter(edge => ids.has(edge.source) && ids.has(edge.target))
  if (active && ids.has(active)) {
    const next = new Map<string, Map<string, Edge>>()
    const connect = (from: string, to: string, edge: Edge) => {
      if (!next.has(from)) next.set(from, new Map())
      const neighbors = next.get(from)!
      if (!neighbors.has(to)) neighbors.set(to, edge)
    }
    for (const edge of validEdges) {
      if (direction !== 'upstream') connect(edge.source, edge.target, edge)
      if (direction !== 'downstream') connect(edge.target, edge.source, edge)
    }
    const distance = new Map([[active, 0]])
    const links = new Set<Edge>()
    for (const [id, hop] of distance) {
      if (hop >= depth || distance.size === 13) break
      const neighbors = next.get(id)
      for (const neighbor of [...(neighbors?.keys() ?? [])].sort()) {
        if (distance.has(neighbor)) continue
        distance.set(neighbor, hop + 1)
        links.add(neighbors!.get(neighbor)!)
        if (distance.size === 13) break
      }
    }
    for (const edge of validEdges) {
      const from = distance.get(edge.source), to = distance.get(edge.target)
      if (from === undefined || to === undefined) continue
      if (depth === 1 && from !== 0 && to !== 0) continue
      if ((direction === 'upstream' && from <= to) || (direction === 'downstream' && from >= to)) continue
      links.add(edge)
    }
    return { ids: [...distance.keys()], edges: [...links].slice(0, 24), distance, label: depth === 1 ? 'Direct connections' : 'Within 2 hops' }
  }

  const symbols = nodes.filter(node => node.type !== 'FILE')
  const modules = symbols.filter(node => node.type === 'MODULE')
  const overview = !impact.length && symbols.length > 18 && modules.length > 0
  const routes = symbols.filter(node => node.route_path)
  const componentIds = new Set(edges.filter(edge => edge.type === 'RENDERS').map(edge => edge.target))
  const candidates = overview ? symbols.filter(node =>
    node.type === 'MODULE' || node.route_path || componentIds.has(node.id),
  ) : symbols
  const allowed = new Set(candidates.map(node => node.id))
  const moduleByFile = new Map(modules.map(node => [node.file_path, node.id]))
  const nodeById = new Map(nodes.map(node => [node.id, node]))
  const overviewEdges = new Map<string, Edge>()
  for (const edge of validEdges) {
    const target = overview && edge.type === 'IMPORTS' && !allowed.has(edge.target)
      ? moduleByFile.get(nodeById.get(edge.target)!.file_path) : edge.target
    if (!target || !allowed.has(edge.source) || !allowed.has(target)) continue
    if (overview && edge.source === target) continue
    overviewEdges.set(JSON.stringify([edge.source, target, edge.type]), { ...edge, target })
  }
  const degree = new Map<string, number>()
  for (const { source, target, type } of overviewEdges.values()) {
    const weight = overview && type === 'IMPORTS' ? 3 : 1
    degree.set(source, (degree.get(source) ?? 0) + weight)
    degree.set(target, (degree.get(target) ?? 0) + weight)
  }
  const selected = new Set([...new Set([
    ...impact.filter(id => ids.has(id)),
    ...routes.slice(0, 3).map(node => node.id),
    ...candidates.sort((a, b) => (degree.get(b.id) ?? 0) - (degree.get(a.id) ?? 0) || a.id.localeCompare(b.id))
      .map(node => node.id),
  ])].slice(0, overview ? 8 : 12))
  const selectedEdges = (overview ? [...overviewEdges.values()] : validEdges)
    .filter(edge => selected.has(edge.source) && selected.has(edge.target))
  return {
    ids: [...selected],
    edges: selectedEdges.slice(0, overview ? 12 : 24),
    distance: new Map<string, number>(),
    label: impact.length ? 'Impact overview' : overview ? 'Key modules' : 'Overview',
  }
}
