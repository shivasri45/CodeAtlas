import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import {
  Activity, Braces, ChevronDown, CircleHelp, FolderGit2, GitBranch, GitCommitHorizontal, History,
  LayoutGrid, Moon, Network, PanelLeftClose, PanelLeftOpen, Search, Sun, Triangle, Workflow,
} from 'lucide-react'
import { api, errorText, url } from './lib/api'
import type { Impact, Location, Refs, Repository, Workspace } from './lib/types'
import { Button, Note } from './components/ui/primitives'
import Overview from './views/Overview'

const Intelligence = lazy(() => import('./views/Intelligence'))
const TimeMachine = lazy(() => import('./views/TimeMachine'))
const Lab = lazy(() => import('./views/Lab'))

const navigation = [
  { id: 'overview', name: 'Overview', icon: LayoutGrid },
  { id: 'intelligence', name: 'Intelligence', icon: Network },
  { id: 'history', name: 'Time Machine', icon: History },
  { id: 'lab', name: 'Developer Lab', icon: Workflow },
] as const
type View = typeof navigation[number]['id']

export default function App() {
  const [view, setView] = useState<View>('overview')
  const [collapsed, setCollapsed] = useState(false)
  const [theme, setTheme] = useState(() => localStorage.getItem('codeatlas-theme') === 'light' ? 'light' : 'dark')
  const [repositories, setRepositories] = useState<Repository[]>([])
  const [repositoryId, setRepositoryId] = useState('')
  const [branch, setBranch] = useState('HEAD')
  const [commit, setCommit] = useState('')
  const [refs, setRefs] = useState<Refs>()
  const [workspace, setWorkspace] = useState<Workspace>()
  const [reloadKey, setReloadKey] = useState(0)
  const [error, setError] = useState('')
  const [online, setOnline] = useState(false)
  const [query, setQuery] = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  const [location, setLocation] = useState<Location>()
  const [impact, setImpact] = useState<Impact>()
  const search = useRef<HTMLInputElement>(null)
  const repo = repositories.find(item => item.id === repositoryId)
  const repositoryPath = '/api/repositories/' + repositoryId

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark')
    localStorage.setItem('codeatlas-theme', theme)
  }, [theme])

  useEffect(() => {
    function keydown(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        search.current?.focus()
      }
      if (event.key === 'Escape') setSearchOpen(false)
    }
    window.addEventListener('keydown', keydown)
    return () => window.removeEventListener('keydown', keydown)
  }, [])

  const refresh = useCallback(async () => {
    try {
      const items = await api<Repository[]>('/api/repositories')
      setRepositories(items)
      setRepositoryId(previous => items.some(item => item.id === previous) ? previous :
        items.find(item => item.status === 'ready')?.id || items[0]?.id || '')
      setOnline(true)
      setError('')
    } catch (cause) {
      setOnline(false)
      setError(errorText(cause))
    }
  }, [])

  useEffect(() => { void refresh() }, [refresh])

  useEffect(() => {
    if (!repositoryId || repo?.status !== 'ready') return
    const controller = new AbortController()
    api<Refs>(url(repositoryPath + '/refs', { branch }), { signal: controller.signal }).then(setRefs)
      .catch(cause => { if (!controller.signal.aborted) setError(errorText(cause)) })
    return () => controller.abort()
  }, [repositoryId, repositoryPath, branch, repo?.status, reloadKey])

  useEffect(() => {
    if (!repositoryId || repo?.status !== 'ready') return
    const controller = new AbortController()
    api<Workspace>(url(repositoryPath + '/workspace', { ref: commit || branch }), { signal: controller.signal })
      .then(value => { setWorkspace(value); setError('') })
      .catch(cause => { if (!controller.signal.aborted) setError(errorText(cause)) })
    return () => controller.abort()
  }, [repositoryId, repositoryPath, branch, commit, repo?.status, reloadKey])

  function selectRepository(id: string) {
    setRepositoryId(id)
    setBranch('HEAD')
    setCommit('')
    setRefs(undefined)
    setWorkspace(undefined)
    setImpact(undefined)
    setLocation(undefined)
    setError('')
  }

  function selectRevision(nextBranch: string, nextCommit: string) {
    setBranch(nextBranch)
    setCommit(nextCommit)
    setWorkspace(undefined)
    setImpact(undefined)
    setLocation(undefined)
  }

  function openFile(next: Location, sha?: string) {
    if (sha && sha !== workspace?.commit_sha) {
      setCommit(sha)
      setWorkspace(undefined)
      setImpact(undefined)
    }
    setLocation(next)
    setSearchOpen(false)
    setQuery('')
    setView('intelligence')
  }

  const results = query.trim() ? workspace?.nodes.filter(node =>
    node.type !== 'FILE' && (node.id + ' ' + node.file_path).toLowerCase().includes(query.trim().toLowerCase()),
  ).slice(0, 12) ?? [] : []
  const commitOptions = refs?.commits ?? []
  const heading = navigation.find(item => item.id === view)?.name

  return (
    <div className={'layout' + (collapsed ? ' nav-collapsed' : '')}>
      <aside className="sidebar" aria-label="Main navigation">
        <div className="brand">
          <div className="brand-icon"><Braces size={21} strokeWidth={2.6} /></div>
          <div><strong>CodeAtlas</strong><span>Repository intelligence</span></div>
        </div>
        <div className="sidebar-section">
          <span className="eyebrow nav-caption">WORKSPACE</span>
          {navigation.map(({ id, name, icon: Icon }) => (
            <button key={id} className={'nav-item' + (view === id ? ' active' : '')} title={name}
              aria-current={view === id ? 'page' : undefined} onClick={() => setView(id)}>
              <Icon size={18} /><span>{name}</span>
            </button>
          ))}
        </div>
        <div className="sidebar-section repository-nav">
          <span className="eyebrow nav-caption">REPOSITORIES</span>
          {repositories.length ? repositories.slice(0, 6).map(item => (
            <button className={'nav-item repo-nav' + (item.id === repositoryId ? ' selected' : '')}
              key={item.id} title={item.name} onClick={() => selectRepository(item.id)}>
              <FolderGit2 size={17} /><span>{item.name}</span>
            </button>
          )) : <span className="sidebar-empty">No repositories imported</span>}
        </div>
        <div className="sidebar-footer">
          <button className="nav-item" onClick={() => open((import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000') + '/docs', '_blank', 'noopener,noreferrer')}
            title="API documentation"><CircleHelp size={17} /><span>API documentation</span></button>
          <button className="nav-item" onClick={() => setCollapsed(value => !value)} title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}>
            {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}<span>Collapse sidebar</span>
          </button>
        </div>
      </aside>
      <div className="main-column">
        <header className="topbar">
          <div className="top-selectors">
            <label className="select-frame"><FolderGit2 size={16} /><select aria-label="Repository" value={repositoryId} onChange={event => selectRepository(event.target.value)}>
              <option value="" disabled>Select repository</option>
              {repositories.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
            </select><ChevronDown size={13} /></label>
            <label className="select-frame"><GitBranch size={16} /><select aria-label="Branch" value={branch}
              onChange={event => selectRevision(event.target.value, '')}>
              <option value="HEAD">HEAD</option>
              {refs?.branches.map(item => <option value={item.ref} key={item.ref}>{item.name}</option>)}
            </select><ChevronDown size={13} /></label>
            <label className="select-frame commit-select"><GitCommitHorizontal size={16} /><select aria-label="Commit" value={commit}
              onChange={event => selectRevision(branch, event.target.value)}>
              <option value="">{refs ? refs.head.slice(0, 8) + ' · branch tip' : 'Branch tip'}</option>
              {commit && !commitOptions.some(item => item.sha === commit) && <option value={commit}>{commit.slice(0, 8)}</option>}
              {commitOptions.map(item => <option value={item.sha} key={item.sha}>{item.sha.slice(0, 8)} · {item.message}</option>)}
            </select><ChevronDown size={13} /></label>
          </div>
          <div className="top-actions">
            <div className="global-search">
              <Search size={16} />
              <input ref={search} aria-label="Search symbols" placeholder="Search symbols…" value={query}
                onFocus={() => setSearchOpen(true)} onBlur={() => setSearchOpen(false)}
                onChange={event => setQuery(event.target.value)}
                onKeyDown={event => { if (event.key === 'Enter' && results[0]) openFile(results[0]) }} />
              <kbd>Ctrl K</kbd>
              {searchOpen && query.trim() && <div className="search-results">
                {results.length ? results.map(node => (
                  <button key={node.id} onMouseDown={event => event.preventDefault()} onClick={() => openFile(node)}>
                    <Braces size={16} /><span><strong>{node.label}</strong><small>{node.file_path}:{node.start_line}</small></span>
                  </button>
                )) : <Note>{workspace ? 'No matching symbols in this commit.' : 'Select an indexed repository to search.'}</Note>}
              </div>}
            </div>
            <Button variant="ghost" className="icon-button" aria-label={'Enable ' + (theme === 'dark' ? 'light' : 'dark') + ' theme'}
              onClick={() => setTheme(value => value === 'dark' ? 'light' : 'dark')}>{theme === 'dark' ? <Sun size={19} /> : <Moon size={19} />}</Button>
          </div>
        </header>
        <main className={'main-content view-' + view}>
          <div className="breadcrumb"><Triangle size={13} /><span>Workspace</span><span className="crumb-divider">/</span><strong>{heading}</strong>
            <span className={'api-status' + (online ? ' online' : '')}><Activity size={14} />{online ? 'API connected' : 'API unavailable'}</span>
          </div>
          {error && <Note error>{error} <button className="text-link" onClick={() => {
            setReloadKey(value => value + 1)
            void refresh()
          }}>Retry connection</button></Note>}
          {view === 'overview' && <Overview repo={repo} workspace={workspace} repositoryPath={repositoryPath}
            onImported={id => { void refresh().then(() => selectRepository(id)) }}
            openFile={openFile} openWorkspace={() => setView('intelligence')} />}
          <Suspense fallback={<Note>Loading workspace view…</Note>}>
          {view === 'intelligence' && <Intelligence key={repositoryId + ':' + (commit || branch)} workspace={workspace}
            repo={repo} revision={commit || branch} repositoryPath={repositoryPath} location={location}
            onLocation={setLocation} impact={impact} theme={theme} />}
          {view === 'history' && <TimeMachine key={repositoryId} repo={repo} refs={refs} openFile={openFile} />}
          {view === 'lab' && <Lab key={repositoryId + ':' + (commit || branch)} repo={repo}
            workspace={workspace} repositoryPath={repositoryPath} openFile={openFile}
            onImpact={result => { setImpact(result); setView('intelligence') }}
            onCoverage={() => setReloadKey(value => value + 1)} />}
          </Suspense>
        </main>
      </div>
    </div>
  )
}
