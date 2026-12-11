import path from 'node:path'
import ts from 'typescript'

const methods = new Set(['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'])
const extensions = /\.(?:js|jsx|ts|tsx)$/
const reservedPages = new Set(['_app', '_document', '_error', '404', '500'])

export function nextRoutes(files, roots) {
  const routes = new Map()
  for (const root of roots.sort((a, b) => a.length - b.length)) {
    const prefix = root === '.' ? '' : root + '/'
    for (const router of ['app', 'pages']) {
      const rootPath = prefix + router + '/'
      const base = files.some(file => file.startsWith(rootPath)) ? rootPath : prefix + 'src/' + router + '/'
      for (const file of files) {
        if (!file.startsWith(base)) continue
        routes.delete(file)
        if (!extensions.test(file) || file.endsWith('.d.ts')) continue
        const parts = file.slice(base.length).replace(extensions, '').split('/')
        const leaf = parts.pop()
        if (router === 'app') {
          if (!['page', 'route'].includes(leaf) || parts.some(segment => segment.startsWith('_') ||
              /^\(\.{1,3}\)/.test(segment))) continue
          const segments = parts.filter(segment => !segment.startsWith('@') && !/^\([^)]*\)$/.test(segment))
          routes.set(file, { framework: 'nextjs', path: '/' + segments.join('/'), router, kind: leaf === 'route' ? 'handler' : 'page' })
        } else {
          if (!parts.length && reservedPages.has(leaf)) continue
          const kind = parts[0] === 'api' ? 'api' : 'page'
          if (leaf !== 'index') parts.push(leaf)
          routes.set(file, { framework: 'nextjs', path: '/' + parts.join('/'), router, kind })
        }
      }
    }
  }
  return routes
}

export function nextEntry(route, node, name) {
  if (!route) return undefined
  const modifiers = new Set(ts.canHaveModifiers(node) ? ts.getModifiers(node)?.map(item => item.kind) : [])
  if (route.kind === 'handler' && methods.has(name) && modifiers.has(ts.SyntaxKind.ExportKeyword)) {
    return { ...route, methods: [name] }
  }
  if (route.kind !== 'handler' && modifiers.has(ts.SyntaxKind.DefaultKeyword)) {
    return { ...route, methods: route.kind === 'page' ? ['GET'] : [] }
  }
}

export function nextExportEntries(route, node) {
  if (!route || !ts.isExportDeclaration(node) || !node.exportClause ||
      !ts.isNamedExports(node.exportClause) || node.isTypeOnly) return []
  return node.exportClause.elements.filter(item => !item.isTypeOnly).flatMap(item => {
    const name = item.name.text
    if (route.kind === 'handler' ? !methods.has(name) : name !== 'default') return []
    const verbs = route.kind === 'handler' ? [name] : route.kind === 'page' ? ['GET'] : []
    return [{ item, name, metadata: { ...route, methods: verbs } }]
  })
}

export function defaultEntryName(file) {
  return path.basename(file, path.extname(file))
}
