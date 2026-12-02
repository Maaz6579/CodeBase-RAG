'use client';

import { ChangeEvent, FormEvent, useEffect, useMemo, useState } from 'react';

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000';
type Project = { id: string; name: string; status: string };
type Summary = { files: number; parsed_files: number; best_effort_files: number; unsupported_files: number; parse_errors: number; symbols: number; relationships: number; languages: string[]; last_updated: string | null };
type Node = { id: string; type: string; label: string; path?: string; start_line?: number; end_line?: number; symbol_id?: number; language?: string; external?: boolean };
type Edge = { id: string; source: string; target: string; type: string; line: number; evidence: string; confidence: string };
type Graph = { nodes: Node[]; edges: Edge[]; truncated: boolean };
type SymbolInfo = { id: number; file_path: string; qualified_name: string; symbol_name: string; symbol_type: string; start_line: number; end_line: number };

export default function CodeIntelligencePage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState('');
  const [summary, setSummary] = useState<Summary | null>(null);
  const [graph, setGraph] = useState<Graph>({ nodes: [], edges: [], truncated: false });
  const [symbols, setSymbols] = useState<SymbolInfo[]>([]);
  const [selected, setSelected] = useState<Node | null>(null);
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(150);
  const [loading, setLoading] = useState(false);
  const [searching, setSearching] = useState(false);
  const [searchSubmitted, setSearchSubmitted] = useState(false);
  const [error, setError] = useState('');

  async function request<T>(path: string, options?: RequestInit): Promise<T> {
    const response = await fetch(`${API}${path}`, options);
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail ?? 'Request failed');
    return data;
  }

  useEffect(() => {
    request<Project[]>('/api/projects').then((items) => {
      setProjects(items);
      if (items[0]) setProjectId(items[0].id);
    }).catch((reason: Error) => setError(reason.message));
  }, []);

  useEffect(() => {
    if (!projectId) return;
    setLoading(true); setError(''); setSearchSubmitted(false); setQuery('');
    Promise.all([
      request<Summary>(`/api/v2/projects/${projectId}/structure/summary`),
      request<Graph>(`/api/v2/projects/${projectId}/graph?limit=${limit}&edge_limit=${limit * 3}`),
      request<{ items: SymbolInfo[] }>(`/api/v2/projects/${projectId}/symbols?limit=200`),
    ]).then(([nextSummary, nextGraph, nextSymbols]) => {
      setSummary(nextSummary); setGraph(nextGraph); setSymbols(nextSymbols.items); setSelected(null);
    }).catch((reason: Error) => {
      setSummary(null); setGraph({ nodes: [], edges: [], truncated: false }); setSymbols([]); setError(reason.message);
    }).finally(() => setLoading(false));
  }, [projectId, limit]);

  const positions = useMemo(() => new Map(graph.nodes.map((node, index) => [node.id, { x: 70 + (index % 5) * 205, y: 55 + Math.floor(index / 5) * 90 }])), [graph.nodes]);

  function refresh(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file || !projectId) return;
    const body = new FormData(); body.append('file', file); setLoading(true); setError('');
    request(`/api/v2/projects/${projectId}/structure/refresh`, { method: 'POST', body }).then(() => window.location.reload()).catch((reason: Error) => setError(reason.message)).finally(() => setLoading(false));
  }

  async function searchSymbols(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!projectId) { setError('Select a repository before searching.'); return; }
    const term = query.trim();
    if (!term) { setSearchSubmitted(false); setError('Enter a symbol name or file path to search.'); return; }
    setSearching(true); setSearchSubmitted(true); setError('');
    try {
      const result = await request<{ items: SymbolInfo[] }>(`/api/v2/projects/${projectId}/symbols?q=${encodeURIComponent(term)}&limit=200`);
      setSymbols(result.items);
    } catch (reason) {
      setError((reason as Error).message); setSymbols([]);
    } finally {
      setSearching(false);
    }
  }

  const visibleSymbols = symbols;
  const nodeColor: Record<string, string> = { file: '#6ea8fe', class: '#d59cff', interface: '#d59cff', trait: '#f0c674', function: '#65d6a1', method: '#65d6a1', external: '#8993a4' };
  const sourceUrl = (path: string) => `${API}/api/projects/${projectId}/files/${path.split('/').map(encodeURIComponent).join('/')}`;

  return <div className="shell">
    <header className="topbar"><div className="brand"><span className="brand-mark">◈</span> CodebaseGPT <span className="eyebrow">CODE INTELLIGENCE</span></div><a className="small muted" href="/">Back to workspace</a></header>
    <main style={{ maxWidth: 1400, width: '100%', margin: '0 auto', padding: 28 }}>
      <section className="hero" style={{ marginBottom: 20 }}><div className="eyebrow">Structure-aware navigation</div><h1>See how the code fits together.</h1><p>Python symbols and calls are AST-verified. PHP and other supported languages are conservative best-effort results; unsupported file types remain file nodes only.</p>
        <form className="toolbar" onSubmit={searchSymbols}>
          <select className="search" value={projectId} onChange={(event) => setProjectId(event.target.value)}><option value="">Select repository</option>{projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}</select>
          <input className="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search symbol or file" aria-label="Search symbol or a file" />
          <button className="btn" type="submit" disabled={searching}>{searching ? 'Searching...' : 'Search'}</button>
          <select className="search" value={limit} onChange={(event) => setLimit(Number(event.target.value))}><option value={75}>75 nodes</option><option value={150}>150 nodes</option><option value={300}>300 nodes</option></select>
          <label className="btn">Refresh structure<input hidden type="file" accept=".zip" onChange={refresh} /></label>
        </form>
        {searchSubmitted && !searching && !error && <div className="muted" style={{ marginTop: 10 }}>Showing {visibleSymbols.length} match{visibleSymbols.length === 1 ? '' : 'es'} for <code>{query}</code>. Scroll to the Symbols section below for the results.</div>}
      </section>
      {error && <div className="source-card" style={{ color: '#ff9c9c', marginBottom: 20 }}>{error}</div>}
      {summary && <section className="workspace" style={{ display: 'grid', gridTemplateColumns: 'repeat(8, 1fr)', gap: 10, marginBottom: 20 }}>{[['Files', summary.files], ['Parsed', summary.parsed_files], ['Best effort', summary.best_effort_files], ['Unsupported', summary.unsupported_files], ['Symbols', summary.symbols], ['Relations', summary.relationships], ['Parse errors', summary.parse_errors], ['Languages', summary.languages.join(', ') || '—']].map(([label, value]) => <div className="chat-box" key={String(label)}><div className="eyebrow">{label}</div><strong>{value}</strong></div>)}</section>}
      {loading && <div className="empty">Loading structure...</div>}
      {!loading && projectId && !graph.nodes.length && <div className="empty">No structure is indexed for this repository yet. Refresh it with a repository ZIP.</div>}
      {graph.nodes.length > 0 && <section className="chat-box" style={{ overflow: 'auto', marginBottom: 20 }}><div className="panel-title"><h2>Dependency graph</h2><span className="badge">{graph.nodes.length} nodes · {graph.edges.length} edges{graph.truncated ? ' · limited' : ''}</span></div><svg viewBox="0 0 1100 620" width="100%" height="620" role="img" aria-label="Repository dependency graph">{graph.edges.map((edge) => { const from = positions.get(edge.source); const to = positions.get(edge.target); return from && to ? <line key={edge.id} x1={from.x + 55} y1={from.y + 18} x2={to.x + 55} y2={to.y + 18} stroke={edge.type === 'inheritance' || edge.type === 'implementation' ? '#d59cff' : edge.type === 'call' ? '#65d6a1' : '#6ea8fe'} strokeWidth="1.5" opacity="0.65" /> : null; })}{graph.nodes.map((node) => { const position = positions.get(node.id); return position ? <g key={node.id} transform={`translate(${position.x},${position.y})`} onClick={() => setSelected(node)} style={{ cursor: 'pointer' }}><rect width="170" height="38" rx="7" fill="#151d2a" stroke={nodeColor[node.type] ?? '#8993a4'} strokeWidth={selected?.id === node.id ? 3 : 1.5} /><text x="10" y="16" fill="#f0f4fb" fontSize="11">{node.label.length > 24 ? `${node.label.slice(0, 24)}...` : node.label}</text><text x="10" y="30" fill={nodeColor[node.type] ?? '#8993a4'} fontSize="9">{node.type}{node.start_line ? ` · Ln ${node.start_line}-${node.end_line ?? node.start_line}` : ''}</text></g> : null; })}</svg><div className="small muted">Legend: <span style={{ color: '#6ea8fe' }}>files/imports</span> · <span style={{ color: '#65d6a1' }}>functions/calls</span> · <span style={{ color: '#d59cff' }}>classes/inheritance</span> · edges include type, confidence, and source evidence.</div></section>}
      {selected && <section className="source-card" style={{ marginBottom: 20 }}><div className="panel-title"><h2>{selected.label}</h2><button className="btn" onClick={() => setSelected(null)}>Close</button></div><p className="small muted">{selected.type} · {selected.path ?? 'external dependency'}{selected.start_line ? `:${selected.start_line}-${selected.end_line ?? selected.start_line}` : ''}</p>{selected.path && <a className="btn" href={sourceUrl(selected.path)} target="_blank" rel="noreferrer">Open source location</a>}</section>}
      <section className="chat-box"><div className="panel-title"><h2>Symbols</h2><span className="badge">{visibleSymbols.length}</span></div>{visibleSymbols.length === 0 && <div className="empty">{searchSubmitted ? `No symbols or files matched "${query}".` : 'No symbols are indexed for this repository yet.'}</div>}{visibleSymbols.slice(0, 100).map((symbol) => <button className="file-item" key={symbol.id} onClick={() => setSelected({ id: `symbol:${symbol.id}`, type: symbol.symbol_type, label: symbol.qualified_name, path: symbol.file_path, symbol_id: symbol.id, start_line: symbol.start_line, end_line: symbol.end_line })}>{symbol.qualified_name}<span className="muted" style={{ float: 'right' }}>{symbol.file_path}:{symbol.start_line}-{symbol.end_line}</span></button>)}</section>
    </main>
  </div>;
}
