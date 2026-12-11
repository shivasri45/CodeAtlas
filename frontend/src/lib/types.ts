export type Repository = {
  id: string; name: string; repo_url: string; status: string; progress: number
  status_message?: string; error_message?: string; default_branch?: string
  file_count: number; symbol_count: number; edge_count: number
}
export type NamedRef = { ref: string; name: string }
export type Commit = { sha: string; message: string; date: string }
export type Refs = { head: string; branches: NamedRef[]; tags: NamedRef[]; commits: Commit[] }
export type Location = { file_path: string; start_line: number; end_line: number }
export type Node = Location & {
  id: string; label: string; type: string; complexity?: number; runtime_status?: string | null
  coverage_status?: string | null
  is_test?: boolean; is_route?: boolean
  route_path?: string | null; route_methods?: string[] | null
}
export type Edge = { source: string; target: string; type: string; resolution?: string }
export type Health = {
  coverage: { line_coverage_percent: number | null; executed_line_count: number; measured_line_count: number }
  cyclomatic_complexity: { average: number | null; maximum: number | null }
}
export type Workspace = {
  repository: Repository; commit_sha: string; nodes: Node[]; edges: Edge[]
  languages: { name: string; files: number }[]
  hotspots: { path: string; symbols: number; complexity: number }[]
  health: Health; runtime_report_imported: boolean
}
export type Citation = Location & { raw_citation: string; status: string; reason: string }
export type Verification = {
  answer?: string
  insufficient_evidence: boolean
  citations: Citation[]
  claims: { claim_text: string; status: string; reason: string; citations: Citation[] }[]
}
export type Change = {
  category: string; before: (Location & { symbol_id: string; signature: string }) | null
  after: (Location & { symbol_id: string; signature: string }) | null
  similarity?: number; body_changed?: boolean
}
export type Dependency = { source_file: string; target: string; edge_type: string; external: boolean }
export type Comparison = {
  base_sha: string; target_sha: string; change_counts: Record<string, number>; changes: Change[]
  dependency_deltas: { added: Dependency[]; removed: Dependency[] }
  commit_messages: { target_only: { sha: string; message: string }[]; base_only: { sha: string; message: string }[] }
  cache: { cache_hits: number; parsed_blobs: number }
}
export type Rule = { source_glob: string; forbid_import_glob: string }
export type Violation = { kind: string; source_file?: string; target_file?: string; cycle?: string[]; rule?: Rule }
export type Drift = { introduced: Violation[]; resolved: Violation[]; persisting: Violation[]; comparison_complete: boolean }
export type Impact = {
  risk_level: string
  directly_affected: { symbol_id: string; file_path: string; start_line: number; end_line: number }[]
  transitively_affected: { symbol_id: string; file_path: string; start_line: number; end_line: number }[]
  impacted_endpoints: { symbol_id: string }[]
  relevant_tests: { symbol_id: string }[]
  risk_factors: { code: string; description: string }[]
}
export type Plan = {
  reading_order: (Location & { symbol_id: string; reason: string })[]
  walkthrough: Dependency[]
  quiz: { question: string; choices: string[]; answer: string; evidence: Location }[]
}
export type Run = {
  id: string; status: 'queued' | 'running' | 'completed' | 'failed'; generation: string; created_at: string
  completed_questions: number; total_questions: number; error?: string
  modes?: { mode: string; metrics: Record<string, number | null>; runtime_questions: number }[]
}
