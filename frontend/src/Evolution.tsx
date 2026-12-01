import { useEffect, useState, type FormEvent } from 'react';
import { FlaskConical, FolderOpen, Save, Trash2, Wand2 } from 'lucide-react';
import { api } from './replay';

type EvolutionListItem = {
  id: string; name: string; round: number; status: string; saved_path: string | null; created_at: string;
};
type ChangedFile = { path: string; content: string };
type EvolutionState = {
  id: string; name: string; round: number; plan: string; files: ChangedFile[]; used: { id: string; insight: string }[]; status: string; saved_path: string | null;
  verify_result?: { win_rate: number | null; verdict: string; note?: string; results?: { opponent: string; win_rate: number | null; score_rate?: number | null; error?: string }[] };
};
type VerifyRun = {
  status: string;
  completed?: number;
  total?: number;
  current?: string;
  results?: { opponent: string; win_rate: number | null; score_rate?: number | null; error?: string }[];
  aggregate?: { win_rate: number | null; verdict: string; note?: string };
};

const ACCEPT = '.zip,.py';

export function Evolution() {
  const [list, setList] = useState<EvolutionListItem[]>([]);
  const [session, setSession] = useState<EvolutionState | null>(null);
  const [name, setName] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [savedPath, setSavedPath] = useState('');
  const [verifying, setVerifying] = useState(false);
  const [verifyRun, setVerifyRun] = useState<VerifyRun | null>(null);
  const [linkingPlatform, setLinkingPlatform] = useState(false);
  const [platformLink, setPlatformLink] = useState<{ verdict: string; stats: { wins: number; losses: number; draws: number; total: number }; note: string } | null>(null);

  function refreshList() {
    api<EvolutionListItem[]>('/api/evolution').then(setList).catch(() => setList([]));
  }

  useEffect(refreshList, []);

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || !name.trim()) return;
    setPending(true);
    setError('');
    setSession(null);
    setSavedPath('');
    try {
      const body = new FormData();
      body.set('file', file);
      body.set('name', name.trim());
      const result = await api<EvolutionState>('/api/evolution/start', { method: 'POST', body });
      setSession(result);
      refreshList();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setPending(false);
    }
  }

  async function saveSession() {
    if (!session) return;
    setPending(true);
    setError('');
    try {
      const result = await api<{ saved_path: string }>(`/api/evolution/${session.id}/iterate`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'save' }),
      });
      setSavedPath(result.saved_path);
      setSession((current) => current ? { ...current, status: 'saved', saved_path: result.saved_path } : current);
      refreshList();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setPending(false);
    }
  }

  async function continueIterate() {
    if (!session) return;
    setPending(true);
    setError('');
    try {
      const result = await api<EvolutionState>(`/api/evolution/${session.id}/iterate`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'continue', feedback }),
      });
      setSession(result);
      setFeedback('');
      refreshList();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setPending(false);
    }
  }

  async function revealSession() {
    if (!session) return;
    setError('');
    try {
      await api(`/api/evolution/${session.id}/reveal`, { method: 'POST' });
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function removeSession(id: string) {
    if (!window.confirm('删除这次改进会话？已保存的 zip 提交包会保留在磁盘。')) return;
    setError('');
    try {
      await api(`/api/evolution/${id}`, { method: 'DELETE' });
      if (session?.id === id) setSession(null);
      refreshList();
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  function openSession(id: string) {
    setError('');
    api<EvolutionState>(`/api/evolution/${id}`).then((result) => {
      setSession(result);
      setSavedPath(result.saved_path ?? '');
    }).catch((reason) => setError((reason as Error).message));
  }

  async function autoVerify() {
    if (!session) return;
    setVerifying(true);
    setError('');
    setVerifyRun(null);
    try {
      const { run_id } = await api<{ run_id: string }>(`/api/evolution/${session.id}/auto-verify`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rounds: 20 }),
      });
      let done = false;
      while (!done) {
        await new Promise((resolve) => setTimeout(resolve, 2000));
        const state = await api<VerifyRun>(`/api/evolution/auto-verify/${run_id}`);
        setVerifyRun(state);
        if (state?.status === 'done' || state?.status === 'failed') {
          done = true;
          setVerifying(false);
          if (state?.status === 'done') refreshList();
        }
      }
    } catch (reason) {
      setVerifying(false);
      setError((reason as Error).message);
    }
  }

  async function linkPlatform() {
    if (!session) return;
    setLinkingPlatform(true);
    setError('');
    setPlatformLink(null);
    try {
      const result = await api<{ verdict: string; stats: { wins: number; losses: number; draws: number; total: number }; note: string }>(
        `/api/evolution/${session.id}/auto-link-platform`, { method: 'POST' }
      );
      setPlatformLink(result);
      refreshList();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setLinkingPlatform(false);
    }
  }

  return <section className="panel evolution">
    <header className="panel-head">
      <h2><FlaskConical size={18} />改进策略</h2>
      <span className="form-hint">半自动 plan-reflect-reflexion 循环 · 可改核心模块</span>
    </header>

    <form className="insight-form" onSubmit={start}>
      <label>策略名<input maxLength={80} required value={name} placeholder="例如 SkateGuard_v3_4_0" onChange={(event) => setName(event.target.value)} /></label>
      <label>当前策略源码（player.py 或 zip）
        <input type="file" accept={ACCEPT} required onChange={(event) => setFile(event.currentTarget.files?.[0] ?? null)} />
      </label>
      {file && <p className="form-hint">已选：{file.name}（{file.size} B）</p>}
      <div className="version-actions">
        <button className="button primary" disabled={pending || !file || !name.trim()}>{pending ? '生成中…' : '开始改进'}</button>
      </div>
    </form>

    {error && <p className="error" role="alert">{error}</p>}

    {session && <div className="evolution-session">
      <header className="evolution-round">
        <h3>第 {session.round} 轮 · {session.name}</h3>
        {session.status === 'saved' && <span className="candidate-badge saved">已保存</span>}
      </header>
      {session.plan && <div className="evolution-plan">
        <h4>改进计划</h4>
        <p>{session.plan}</p>
      </div>}
      {session.used.length > 0 && <div className="evolution-used">
        <h4>本轮借鉴的洞察（{session.used.length} 条）</h4>
        <ul>{session.used.map((item) => <li key={item.id}>{item.insight}</li>)}</ul>
      </div>}
      <div className="evolution-files">
        <h4>改动文件（{session.files.length} 个，未列出的原样保留）</h4>
        {session.files.map((item, index) => <details className="evolution-code" key={item.path} open={index === 0}>
          <summary>{item.path}</summary>
          <pre tabIndex={0}>{item.content}</pre>
        </details>)}
      </div>
      {session.status !== 'saved' && <>
        <div className="evolution-feedback">
          <label>反馈意见（选填，继续迭代时告诉教练怎么改）
            <textarea maxLength={2000} value={feedback} placeholder="例如：接敌太保守，希望更激进地抢占优势位…" onChange={(event) => setFeedback(event.target.value)} />
          </label>
        </div>
        <div className="version-actions">
          <button className="button primary" disabled={pending} onClick={saveSession}><Save size={15} />确认保存</button>
          <button className="button" disabled={pending} onClick={continueIterate}><Wand2 size={15} />{pending ? '生成中…' : '继续迭代'}</button>
        </div>
      </>}
      {savedPath && <div className="version-actions">
        <span className="form-hint">已生成提交包（zip，按原目录结构）：{savedPath}</span>
        <button className="button" onClick={revealSession}><FolderOpen size={15} />打开文件位置</button>
      </div>}
      {session.status === 'saved' && <div className="evolution-verify">
        <h4>验证与回写（把这一版的结果写回借鉴过的洞察）</h4>
        <div className="version-actions">
          <button className="button primary" disabled={verifying} onClick={autoVerify}>{verifying ? '验证中…' : '自动验证（本地对手）'}</button>
          <button className="button" disabled={linkingPlatform} onClick={linkPlatform}>{linkingPlatform ? '关联中…' : '关联平台战绩'}</button>
        </div>
        {verifyRun && <div className="verify-run">
          <p>状态：{verifyRun.status}{verifyRun.current ? ` · 正在打 ${verifyRun.current}（${verifyRun.completed}/${verifyRun.total}）` : ''}</p>
          {verifyRun.results && verifyRun.results.length > 0 && <ul>
            {verifyRun.results.map((r) => <li key={r.opponent}>{r.opponent}：{r.error ?? (r.win_rate != null ? `${(r.win_rate * 100).toFixed(0)}%` : '—')}</li>)}
          </ul>}
          {verifyRun.aggregate && <p>本地胜率 <strong>{verifyRun.aggregate.win_rate != null ? `${(verifyRun.aggregate.win_rate * 100).toFixed(1)}%` : '—'}</strong> · {verifyRun.aggregate.verdict === 'win' ? '通过（胜率≥50%）' : '未通过（胜率<50%）'}{verifyRun.aggregate.note ? `（${verifyRun.aggregate.note}）` : ''}</p>}
        </div>}
        {platformLink && <div className="verify-run">
          <p>{platformLink.note} · 判定 {platformLink.verdict === 'win' ? '胜' : platformLink.verdict === 'lose' ? '负' : '平'}</p>
        </div>}
        {!verifyRun && !platformLink && session.verify_result?.note && <div className="verify-run">
          <p>{session.verify_result.note}{session.verify_result.verdict ? ` · ${session.verify_result.verdict === 'win' ? '通过（胜率≥50%）' : session.verify_result.verdict === 'lose' ? '未通过（胜率<50%）' : '平'}` : ''}</p>
          {session.verify_result.results && session.verify_result.results.length > 0 && <ul>
            {session.verify_result.results.map((r) => <li key={r.opponent}>{r.opponent}：{r.error ?? (r.win_rate != null ? `${(r.win_rate * 100).toFixed(0)}%` : '—')}</li>)}
          </ul>}
        </div>}
      </div>}
    </div>}

    {list.length > 0 && <div className="evolution-list">
      <h3>历史会话</h3>
      {list.map((item) => <div key={item.id} className="evolution-row">
        <button className="evaluation-row" onClick={() => openSession(item.id)}>
          <span className="evaluation-row-name"><strong>{item.name}</strong><small>{item.created_at}</small></span>
          <span><small>轮次</small><strong>{item.round}</strong></span>
          <span><small>状态</small><strong>{item.status === 'saved' ? '已保存' : '待确认'}</strong></span>
        </button>
        <button type="button" className="icon-button" aria-label="删除" title="删除" onClick={() => removeSession(item.id)}><Trash2 size={15} /></button>
      </div>)}
    </div>}
  </section>;
}
