import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Bookmark, Check, ChevronRight, Pencil, Plus, Sparkles, Trash2, X } from 'lucide-react';
import { api } from './replay';

type Note = {
  id: string;
  replay_id: string | null;
  title: string;
  content: string;
  created_at: string;
  updated_at: string;
  replay_name?: string;
};

function timeLabel(iso: string) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
}

export function Notes({ replayId, replayName }: { replayId: string; replayName: string }) {
  const [notes, setNotes] = useState<Note[]>([]);
  const [error, setError] = useState('');
  const [loaded, setLoaded] = useState(false);
  const [pending, setPending] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [draft, setDraft] = useState({ title: '', content: '' });
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editing, setEditing] = useState({ title: '', content: '' });
  const [expandedId, setExpandedId] = useState<string | null>(null);

  // 复盘笔记是全局日志：列出所有对局的笔记，切换对局不会让之前的笔记“消失”。
  const load = useCallback(() => {
    setError('');
    api<Note[]>('/api/notes')
      .then((records) => { setNotes(records); setLoaded(true); })
      .catch((reason) => { setError((reason as Error).message); setLoaded(true); });
  }, []);

  useEffect(load, [load]);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft.title.trim() && !draft.content.trim()) return;
    setPending(true);
    setError('');
    try {
      await api('/api/notes', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ replay_id: replayId, title: draft.title.trim(), content: draft.content }),
      });
      setDraft({ title: '', content: '' });
      setShowForm(false);
      load();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setPending(false);
    }
  }

  async function saveEdit(noteId: string) {
    if (!editing.title.trim() && !editing.content.trim()) return;
    setPending(true);
    setError('');
    try {
      await api(`/api/notes/${noteId}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: editing.title.trim(), content: editing.content }),
      });
      setEditingId(null);
      load();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setPending(false);
    }
  }

  async function remove(id: string) {
    if (!window.confirm('删除这条复盘笔记？')) return;
    setError('');
    try {
      await api(`/api/notes/${id}`, { method: 'DELETE' });
      load();
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function extract() {
    setPending(true);
    setError('');
    try {
      const result = await api<{ title: string; content: string }>('/api/notes/extract', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ replay_id: replayId }),
      });
      setDraft({ title: result.title, content: result.content });
      setShowForm(true);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setPending(false);
    }
  }

  function startEdit(note: Note) {
    setEditingId(note.id);
    setEditing({ title: note.title, content: note.content });
  }

  return <section className="panel notes">
    <header className="panel-head">
      <h2><Bookmark size={18} />复盘笔记</h2>
      <div className="insights-head-actions">
        <span className="count">{notes.length} 条</span>
        <button type="button" className="button" disabled={pending} onClick={extract}><Sparkles size={15} />AI 提炼当前对局</button>
        <button type="button" className={showForm ? 'button primary' : 'button'} onClick={() => { setShowForm(!showForm); if (!showForm) setDraft({ title: '', content: '' }); }}>
          <Plus size={15} />{showForm ? '收起' : '新建笔记'}
        </button>
      </div>
    </header>

    {error && <p className="error" role="alert">{error}</p>}

    {showForm && <form className="insight-form" onSubmit={create}>
      <p className="form-hint">将保存到当前对局「{replayName}」</p>
      <label>标题<input maxLength={200} value={draft.title} placeholder="例如：R3 接敌时机复盘" onChange={(event) => setDraft({ ...draft, title: event.target.value })} /></label>
      <label>内容<textarea maxLength={20000} value={draft.content} placeholder="感知 / 决策 / 执行 三层归因…" onChange={(event) => setDraft({ ...draft, content: event.target.value })} /></label>
      <div className="insight-form-actions">
        <span role="status">{pending ? '保存中…' : ''}</span>
        <button className="button primary" disabled={pending || (!draft.title.trim() && !draft.content.trim())}>保存笔记</button>
      </div>
    </form>}

    {!loaded && !error && <p className="status">正在读取复盘笔记…</p>}
    {loaded && !error && notes.length === 0 && <p className="status">还没有复盘笔记。点「AI 提炼当前对局」为当前这场生成草稿，或手动新建。</p>}

    <div className="insight-list">
      {notes.map((note) => <article key={note.id} className={expandedId === note.id ? 'insight-card open' : 'insight-card'}>
        {editingId === note.id ? <div className="note-edit">
          <input maxLength={200} value={editing.title} placeholder="标题" onChange={(event) => setEditing({ ...editing, title: event.target.value })} />
          <textarea maxLength={20000} value={editing.content} placeholder="内容" onChange={(event) => setEditing({ ...editing, content: event.target.value })} />
          <div className="note-actions">
            <span className="form-hint">更新于 {timeLabel(note.updated_at)}</span>
            <button className="button primary" disabled={pending} onClick={() => saveEdit(note.id)}><Check size={14} />保存</button>
            <button className="button" onClick={() => setEditingId(null)}><X size={14} />取消</button>
          </div>
        </div> : <>
          <button type="button" className="insight-row" onClick={() => setExpandedId(expandedId === note.id ? null : note.id)} aria-expanded={expandedId === note.id}>
            <ChevronRight size={14} className={expandedId === note.id ? 'chevron open' : 'chevron'} />
            <span className="insight-row-text">
              <span className="note-title-line">{note.title || '（无标题）'}</span>
              {note.replay_name && <small className="note-replay">{note.replay_name}</small>}
            </span>
            <span className="row-chip">{timeLabel(note.updated_at)}</span>
          </button>
          {expandedId === note.id && <div className="insight-body">
            {note.content ? <p className="note-content">{note.content}</p> : <p className="form-hint">暂无正文。</p>}
            <footer className="insight-meta">
              {note.replay_name && <span>来自：{note.replay_name}</span>}
              <span>更新于 {timeLabel(note.updated_at)}</span>
            </footer>
            <div className="insight-row-actions">
              <button type="button" className="button" onClick={() => startEdit(note)}><Pencil size={14} />编辑</button>
              <button type="button" className="button quiet" onClick={() => remove(note.id)}><Trash2 size={14} />删除</button>
            </div>
          </div>}
        </>}
      </article>)}
    </div>
  </section>;
}
