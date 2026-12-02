'use client';

import { useEffect, useState } from 'react';

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000';
type Project = { id: string; name: string; status: string; file_count: number; chunk_count: number };
type FileInfo = { path: string; language: string };

export default function Home() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [project, setProject] = useState<Project | null>(null);
  const [files, setFiles] = useState<FileInfo[]>([]);
  const [code, setCode] = useState<{ path: string; language: string; content: string } | null>(null);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<Array<{ path:string; start_line:number; end_line:number; content:string }>>([]);
  const [error, setError] = useState('');

  async function request(path: string, options?: RequestInit) { const r = await fetch(`${API}${path}`, options); if (!r.ok) throw new Error((await r.json()).detail ?? 'Request failed'); return r.json(); }
  useEffect(() => { request('/api/projects').then((p: Project[]) => { setProjects(p); if (p[0]) choose(p[0]); }).catch(e => setError(e.message)); }, []);
  async function choose(p: Project) { setProject(p); setFiles(await request(`/api/projects/${p.id}/files`)); }
  async function search(e: React.FormEvent) { e.preventDefault(); if (!project || !query) return; const data = await request('/api/search', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({project_id:project.id, query}) }); setResults(data.results); }
  async function open(path: string) { setCode(await request(`/api/projects/${project?.id}/files/${path}`)); }
  return <div className="shell"><header className="topbar"><div className="brand"><span className="brand-mark">◈</span> CodebaseGPT <span className="eyebrow">PHASE 01</span></div><span className="small muted">● Local workspace</span></header><div className="workspace"><aside className="sidebar"><div className="panel-title"><h2>Repositories</h2></div>{projects.map(p => <button className="repo-card file-item" key={p.id} onClick={() => choose(p)}><div className="repo-name">{p.name}</div><div className="status">● {p.status}</div><div className="small muted">{p.file_count} files · {p.chunk_count} chunks</div></button>)}<label className="btn" style={{display:'block',textAlign:'center',marginTop:16}}>Import ZIP<input hidden type="file" accept=".zip" onChange={async e => { const f=e.target.files?.[0]; if(!f) return; const form=new FormData(); form.append('file',f); try { const p=await request('/api/import/zip',{method:'POST',body:form}); setProjects([p,...projects]); choose(p); } catch(err) { setError((err as Error).message); } }}/></label>{error && <p className="small" style={{color:'#ff9c9c'}}>{error}</p>}</aside><main className="main"><section className="hero"><div className="eyebrow">Repository intelligence</div><h1>{project?.name ?? 'Start with a codebase'}</h1><p>{project ? `${project.file_count} indexed files · ${project.chunk_count} searchable chunks` : 'Import a ZIP to explore implementation details with source-backed answers.'}</p><form className="toolbar" onSubmit={search}><input className="search" value={query} onChange={e=>setQuery(e.target.value)} placeholder="Search symbols, files, and implementation details…"/><button className="btn">Find evidence</button></form></section><section className="editor">{code ? <><div className="editor-head">{code.path}<span className="badge">{code.language}</span></div><pre className="code">{code.content.split('\n').map((line,i)=><span key={i}><span className="line">{String(i+1).padStart(4,' ')}</span>{line}{'\n'}</span>)}</pre></> : <div className="empty">Select a file from the explorer, or run a search to see evidence.</div>}</section></main><aside className="sources"><div className="panel-title"><h2>Evidence</h2><span className="badge">{results.length} matches</span></div>{results.map(r=><button className="source-card" key={`${r.path}-${r.start_line}`} onClick={()=>open(r.path)}><div className="source-path">{r.path} <span>Ln {r.start_line}–{r.end_line}</span></div><pre className="source-code">{r.content}</pre></button>)}{!results.length && <div className="empty">Every result will show a repository-relative path and line range.</div>}<div className="folder">FILE EXPLORER</div>{files.map(f=><button className="file-item" key={f.path} onClick={()=>open(f.path)}>{f.path}<span className="muted" style={{float:'right'}}>{f.language}</span></button>)}</aside></div></div>;
}
