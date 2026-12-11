import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import {
  Braces, CircleHelp, FolderGit2, GitBranch, GitCommitHorizontal, History,
  FlaskConical, LayoutGrid, Moon, Network, Search, Sun,
} from 'lucide-react'
import { api, errorText, url } from './lib/api'
import type { Impact, Location, Refs, Repository, Workspace } from './lib/types'
import { Button, CompassLoader, LoadingStatus, Note, Select } from './components/ui/primitives'
import HeaderCompass from './components/HeaderCompass'
import Overview from './views/Overview'

const Intelligence = lazy(() => import('./views/Intelligence'))
const TimeMachine = lazy(() => import('./views/TimeMachine'))
const Lab = lazy(() => import('./views/Lab'))

const navigation = [
  { id: 'overview', name: 'Overview', icon: LayoutGrid },
  { id: 'intelligence', name: 'Intelligence', icon: Network },
  { id: 'history', name: 'Time Machine', icon: History },
  { id: 'lab', name: 'Developer Lab', icon: FlaskConical },
] as const
type View = typeof navigation[number]['id']

export default function App() {
  const [view, setView] = useState<View>('overview')
  const [theme, setTheme] = useState(() => {
    const saved = localStorage.getItem('codeatlas-theme')
    return saved === 'light' || saved === 'dark' ? saved : matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
  })
  const [repositories, setRepositories] = useState<Repository[]>([])
  const [repositoryId, setRepositoryId] = useState('')
  const [branch, setBranch] = useState('HEAD')
  const [commit, setCommit] = useState('')
  const [refs, setRefs] = useState<Refs>()
  const [workspace, setWorkspace] = useState<Workspace>()
  const [reloadKey, setReloadKey] = useState(0)
  const [error, setError] = useState('')
  const [online, setOnline] = useState<boolean>()
  const [query, setQuery] = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  const [location, setLocation] = useState<Location>()
  const [sourceJump, setSourceJump] = useState(false)
  const [impact, setImpact] = useState<Impact>()
  const finishSourceJump = useCallback(() => setSourceJump(false), [])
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
    setSourceJump(false)
    setError('')
  }

  function selectRevision(nextBranch: string, nextCommit: string) {
    setBranch(nextBranch)
    setCommit(nextCommit)
    setWorkspace(undefined)
    setImpact(undefined)
    setLocation(undefined)
    setSourceJump(false)
  }

  function navigate(next: View) {
    if (view !== next) window.scrollTo(0, 0)
    setSourceJump(false)
    setView(next)
  }

  function selectSource(next: Location) {
    setLocation(next)
    setSourceJump(true)
  }

  function openFile(next: Location, sha?: string) {
    if (sha && sha !== workspace?.commit_sha) {
      setCommit(sha)
      setWorkspace(undefined)
      setImpact(undefined)
    }
    selectSource(next)
    setSearchOpen(false)
    setQuery('')
    setView('intelligence')
  }

  const results = query.trim() ? workspace?.nodes.filter(node =>
    node.type !== 'FILE' && (node.id + ' ' + node.file_path).toLowerCase().includes(query.trim().toLowerCase()),
  ).slice(0, 12) ?? [] : []
  const commitOptions = refs?.commits ?? []
  const loadingRevision = repo?.status === 'ready' && !workspace && !error
  return (
    <div className="layout">
      <a className="skip-link" href="#workspace">Skip to workspace</a>
      <header className="app-header">
        <div className="masthead">
          <button className="brand" onClick={() => navigate('overview')} aria-label="CodeAtlas home">
            <img className="brand-mark" src={import.meta.env.BASE_URL + 'codeatlas-logo.png'} width={36} height={36} alt="" />
            <span>CodeAtlas</span>
          </button>
          <nav className="workspace-nav" aria-label="Main navigation">
          {navigation.map(({ id, name, icon: Icon }) => (
            <button key={id} data-view={id} className={'nav-item' + (view === id ? ' active' : '')} title={name} aria-label={name}
              aria-current={view === id ? 'page' : undefined} onClick={() => navigate(id)}>
              <Icon size={15} aria-hidden="true" /><span>{name}</span>
            </button>
          ))}
          </nav>
          <div className="header-tools">
            <span className={'api-status' + (online === true ? ' online' : online === false ? ' offline' : '')} role="status">
              {online === undefined ? <CompassLoader /> : <span className="api-dot" aria-hidden="true" />}
              <span className="api-message">{online === true ? 'API connected' : online === false ? 'API unavailable' : 'Connecting'}</span>
            </span>
            <a className="button button-ghost icon-button" href={(import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000') + '/docs'}
              target="_blank" rel="noopener noreferrer" title="API documentation" aria-label="API documentation"><CircleHelp size={17} /></a>
            <Button variant="ghost" className="icon-button" aria-label={'Enable ' + (theme === 'dark' ? 'light' : 'dark') + ' theme'}
              onClick={() => setTheme(value => value === 'dark' ? 'light' : 'dark')}>{theme === 'dark' ? <Sun size={17} /> : <Moon size={17} />}</Button>
          </div>
        </div>
        <div className="revision-bar"><div className="topbar">
          <div className="top-selectors">
            <Select
              ariaLabel="Repository"
              value={repositoryId}
              onChange={selectRepository}
              placeholder="Select repository"
              icon={<FolderGit2 size={16} />}
              className="select-frame"
              searchable={repositories.length > 6}
              searchPlaceholder="Filter repositories…"
              options={repositories.map(item => ({ value: item.id, label: item.name }))}
            />
            <Select
              ariaLabel="Branch"
              value={branch}
              onChange={value => selectRevision(value, '')}
              icon={<GitBranch size={16} />}
              className="select-frame"
              options={[
                { value: 'HEAD', label: 'HEAD' },
                ...(refs?.branches.map(item => ({ value: item.ref, label: item.name })) ?? []),
              ]}
            />
            <Select
              ariaLabel="Commit"
              value={commit}
              onChange={value => selectRevision(branch, value)}
              icon={<GitCommitHorizontal size={16} />}
              className="select-frame commit-select"
              monospace
              searchable={commitOptions.length > 6}
              searchPlaceholder="Filter commits…"
              minMenuWidth={280}
              options={[
                { value: '', label: refs ? refs.head.slice(0, 8) + ' · branch tip' : 'Branch tip' },
                ...(commit && !commitOptions.some(item => item.sha === commit)
                  ? [{ value: commit, label: commit.slice(0, 8) }]
                  : []),
                ...commitOptions.map(item => ({
                  value: item.sha,
                  label: item.sha.slice(0, 8) + ' · ' + item.message,
                })),
              ]}
            />
          </div>
            <div className="global-search" onBlur={event => {
              if (!event.currentTarget.contains(event.relatedTarget)) setSearchOpen(false)
            }}>
              <Search size={16} />
              <input ref={search} aria-label="Search symbols" placeholder="Search symbols…" value={query}
                onFocus={() => setSearchOpen(true)}
                onChange={event => setQuery(event.target.value)}
                onKeyDown={event => { if (event.key === 'Enter' && results[0]) openFile(results[0]) }} />
              <kbd>Ctrl K</kbd>
              {searchOpen && query.trim() && <div className="search-results">
                {results.length ? results.map(node => (
                  <button key={node.id} onClick={() => openFile(node)}>
                    <Braces size={16} /><span><strong>{node.label}</strong><small>{node.file_path}:{node.start_line}</small></span>
                  </button>
                )) : <Note>{workspace ? 'No matching symbols in this commit.' : 'Select an indexed repository to search.'}</Note>}
              </div>}
            </div>
        </div></div>
        <HeaderCompass />
      </header>
        <main id="workspace" className={'main-content view-' + view}>
          {error && <Note error>{error} <button className="text-link" onClick={() => {
            setReloadKey(value => value + 1)
            void refresh()
          }}>Retry connection</button></Note>}
          <Suspense fallback={<LoadingStatus>Loading workspace view…</LoadingStatus>}>
          <div key={view} className="workspace-view">
          {view === 'overview' && <Overview repo={repo} workspace={workspace} repositoryPath={repositoryPath} loadingRevision={loadingRevision}
            onImported={id => { void refresh().then(() => selectRepository(id)) }}
            openFile={openFile} openWorkspace={() => navigate('intelligence')} />}
          {view === 'intelligence' && <Intelligence key={repositoryId + ':' + (commit || branch)} workspace={workspace}
            repo={repo} revision={commit || branch} repositoryPath={repositoryPath} location={location} loadingRevision={loadingRevision}
            onLocation={selectSource} sourceJump={sourceJump} finishSourceJump={finishSourceJump} impact={impact} theme={theme} />}
          {view === 'history' && <TimeMachine key={repositoryId} repo={repo} refs={refs} openFile={openFile} theme={theme} />}
          {view === 'lab' && <Lab key={repositoryId + ':' + (commit || branch)} repo={repo}
            workspace={workspace} repositoryPath={repositoryPath} openFile={openFile}
            onImpact={result => { setImpact(result); navigate('intelligence') }}
            onCoverage={() => setReloadKey(value => value + 1)} />}
          </div>
          </Suspense>
        </main>
    </div>
  )
}
