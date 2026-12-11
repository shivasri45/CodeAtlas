import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'
import { fromBinary } from '@bufbuild/protobuf'
import { IndexSchema } from '@scip-code/scip'
import ts from 'typescript'
import { defaultEntryName, nextEntry, nextExportEntries, nextRoutes } from './scip-next.mjs'

const require = createRequire(import.meta.url)
const { files, nextRoots } = JSON.parse(readFileSync('sources.json', 'utf8'))
const routes = nextRoutes(files, nextRoots)
const cli = require.resolve('@sourcegraph/scip-typescript')
execFileSync(process.execPath, [cli, 'index'], { stdio: ['ignore', 'ignore', 'pipe'], timeout: 110_000 })
const index = fromBinary(IndexSchema, readFileSync('index.scip'))
const sources = new Map(files.map(file => [file, ts.createSourceFile(
  file, readFileSync(file, 'utf8'), ts.ScriptTarget.Latest, true,
)]))
const documents = new Map(index.documents.map(document => [document.relativePath.replaceAll('\\', '/'), document]))
const ids = new Map()
const result = []
const links = []
const callers = []
const options = { allowJs: true, moduleResolution: ts.ModuleResolutionKind.Bundler }
const host = {
  fileExists: file => sources.has(path.resolve(file).slice(process.cwd().length + 1).replaceAll('\\', '/')),
  readFile: () => undefined,
}
const moduleId = file => 'js:' + file
const uniqueId = name => name.length <= 500 ? name : 'js:' + createHash('sha256').update(name).digest('hex')
const digest = value => createHash('sha256').update(value).digest('hex')

for (const [file, source] of sources) {
  const language = /\.[cm]?tsx?$/.test(file) ? 'typescript' : 'javascript'
  const module = uniqueId(moduleId(file))
  const route = routes.get(file)
  const symbols = new Map()
  const positions = new Map()
  for (const occurrence of documents.get(file)?.occurrences ?? []) {
    const [line, column] = occurrence.range
    if (line === undefined || column === undefined) continue
    const start = source.getPositionOfLineAndCharacter(line, column)
    positions.set(start, occurrence)
  }
  function record(node, name, kind, parent, qualified) {
    const value = node.getText(source)
    const start = kind === 'MODULE' ? 1 : source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1
    const end = source.getLineAndCharacterOfPosition(Math.max(node.getStart(source), node.end - 1)).line + 1
    const id = kind === 'MODULE' ? module : uniqueId(module + '#' + qualified)
    if (!symbols.has(id) || node.body) {
      symbols.set(id, {
        symbol_id: id, name, qualified_name: qualified, symbol_type: kind, language,
        file_path: file, start_line: start, end_line: end, parent_symbol_id: parent,
        signature: value.split('\n', 1)[0].slice(0, 300), code_hash: digest(value),
        comparison_source_hash: digest(value),
        is_test: /(?:^|\/)(?:tests?|__tests__)\/|\.(?:test|spec)\.[^.]+$/.test(file),
      })
    }
    return id
  }
  function occurrenceFor(node) {
    return node && positions.get(node.getStart(source))
  }
  function reference(owner, node, kind) {
    const occurrence = occurrenceFor(node)
    if (!occurrence?.symbol) return
    const target = occurrence.symbol.startsWith('local ') ? file + ':' + occurrence.symbol : occurrence.symbol
    callers.push([owner, target, kind, source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1])
  }
  record(source, path.basename(file), 'MODULE', null, module)
  function visit(node, parent, prefix) {
    let owner = parent
    let qualified = prefix
    const func = ts.isFunctionDeclaration(node)
    const method = ts.isMethodDeclaration(node)
    const cls = ts.isClassDeclaration(node)
    const arrow = ts.isVariableDeclaration(node) && node.initializer &&
      (ts.isArrowFunction(node.initializer) || ts.isFunctionExpression(node.initializer))
    const defaultModifier = (func || cls) && node.modifiers?.find(item => item.kind === ts.SyntaxKind.DefaultKeyword)
    if ((func || method || cls || arrow) && (node.name || defaultModifier)) {
      const name = node.name?.getText(source) ?? defaultEntryName(file)
      qualified = prefix ? prefix + '.' + name : name
      owner = record(node, name, cls ? 'CLASS' : method ? 'METHOD' : 'FUNCTION', parent, qualified)
      for (const occurrence of [occurrenceFor(node.name), occurrenceFor(defaultModifier || undefined)]) {
        if (occurrence?.symbol && (occurrence.symbolRoles & 1)) {
          ids.set(occurrence.symbol.startsWith('local ') ? file + ':' + occurrence.symbol : occurrence.symbol, owner)
        }
      }
      const exportNode = arrow ? node.parent.parent : node
      const entry = parent === module ? nextEntry(route, exportNode, name) : undefined
      if (entry) symbols.get(owner).route_metadata = entry
    }
    if (route && parent === module && ts.isExportAssignment(node) && !node.isExportEquals && route.kind !== 'handler') {
      const entry = record(node, defaultEntryName(file), 'FUNCTION', module, 'default')
      owner = entry
      symbols.get(entry).route_metadata = { ...route, methods: route.kind === 'page' ? ['GET'] : [] }
      const occurrence = occurrenceFor(node.expression)
      if (occurrence?.symbol) {
        reference(entry, node.expression, 'DEPENDS_ON')
      }
    }
    if (parent === module) {
      for (const { item, name, metadata } of nextExportEntries(route, node)) {
        const entry = record(node, name === 'default' ? defaultEntryName(file) : name, 'FUNCTION', module, 'export.' + name)
        symbols.get(entry).route_metadata = metadata
        reference(entry, item.propertyName ?? item.name, 'DEPENDS_ON')
      }
    }
    if (ts.isCallExpression(node) || ts.isNewExpression(node)) {
      const callee = ts.isPropertyAccessExpression(node.expression) ? node.expression.name : node.expression
      reference(owner, callee, 'CALLS')
    }
    if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
      const tag = node.tagName
      if (ts.isPropertyAccessExpression(tag)) reference(owner, tag.name, 'RENDERS')
      else if (ts.isIdentifier(tag) && /^[A-Z]/.test(tag.text)) reference(owner, tag, 'RENDERS')
    }
    if ((ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) && node.moduleSpecifier &&
        ts.isStringLiteral(node.moduleSpecifier) && node.moduleSpecifier.text.startsWith('.')) {
      const target = ts.resolveModuleName(node.moduleSpecifier.text, path.resolve(file), options, host).resolvedModule
      if (target) {
        const relative = path.relative(process.cwd(), target.resolvedFileName).replaceAll('\\', '/')
        if (sources.has(relative)) {
          const line = source.getLineAndCharacterOfPosition(node.moduleSpecifier.getStart(source)).line + 1
          links.push([module, uniqueId(moduleId(relative)), 'IMPORTS', line])
        }
      }
    }
    ts.forEachChild(node, child => visit(child, owner, qualified))
  }
  visit(source, module, '')
  result.push({ file_path: file, module_name: module, language, symbols: [...symbols.values()] })
}
for (const [caller, target, kind, line] of callers) {
  const callee = ids.get(target)
  if (callee) links.push([caller, callee, kind, line])
}
writeFileSync('graph.json', JSON.stringify({ files: result, links }))
