import { useCallback, useEffect, useRef, useState } from 'react';
import { BookOpenCheck, Crosshair, Download, RefreshCw, Sparkles } from 'lucide-react';
import { api } from './replay';

type PlatformMatch = {
  match_id: string;
  replay_id: string;
  match_time: string | null;
  opponent: string;
  our_side: 'red' | 'blue' | null;
  our_side_label: string;
  our_player: string;
  our_result: 'win' | 'lose' | 'draw' | null;
  our_result_label: string;
  self_play: boolean;
  score: { red: number; blue: number } | null;
  elo: { red_delta?: number; blue_delta?: number } | null;
  duration_s: number | null;
  has_replay: boolean;
  imported: boolean;
  note: string;
  reviewed: boolean;
};

type Candidate = {
  insight: string;
  code: string;
  tags: string[];
  effect: string;
  verify_plan: { opponents?: string; observe?: string; pass_criteria?: string };
};

const resultClass: Record<string, string> = { win: 'win', lose: 'lose', draw: 'draw' };

function timeLabel(iso: string | null) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
}

function durationLabel(seconds: number | null) {
  if (seconds === null || seconds === undefined) return '—';
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return minutes > 0 ? `${minutes} 分 ${rest} 秒` : `${rest} 秒`;
}

function eloDelta(value: number | undefined) {
  if (value === undefined || value === null) return null;
  return (value >= 0 ? '+' : '') + value.toFixed(1);
}

export function Platform({ openReplay, onInsightSaved }: {
  openReplay: (id: string) => void;
  onInsightSaved: () => void;
}) {
  const [matches, setMatches] = useState<PlatformMatch[]>([]);
  const [available, setAvailable] = useState(true);
  const [root, setRoot] = useState('');
  const [error, setError] = useState('');
  const [loaded, setLoaded] = useState(false);
  const [importing, setImporting] = useState('');
  const [extracting, setExtracting] = useState('');
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [candidateMatch, setCandidateMatch] = useState('');
  const candidatesRef = useRef<HTMLDivElement>(null);
  const [saving, setSaving] = useState('');
  const [syncing, setSyncing] = useState(false);
  const [syncError, setSyncError] = useState('');
  const [syncOutput, setSyncOutput] = useState('');
  const [syncRunId, setSyncRunId] = useState('');
  const [filterPlayer, setFilterPlayer] = useState('');
  const [filterResult, setFilterResult] = useState('');
  const [savingReview, setSavingReview] = useState('');

  const load = useCallback(() => {
    setError('');
    api<{ root: string; available: boolean; matches: PlatformMatch[] }>('/api/platform/matches')
      .then((result) => {
        setMatches(result.matches);
        setAvailable(result.available);
        setRoot(result.root);
        setLoaded(true);
      })
      .catch((reason) => { setError((reason as Error).message); setLoaded(true); });
  }, []);

  useEffect(load, [load]);

  async function syncNow() {
    setSyncing(true);
    setSyncError('');
    setSyncOutput('');
    try {
      const { run_id } = await api<{ run_id: string }>('/api/platform/sync', { method: 'POST' });
      setSyncRunId(run_id);
      let done = false;
      while (!done) {
        await new Promise((resolve) => setTimeout(resolve, 1500));
        const state = await api<{ status: string; output: string; error: string | null }>(`/api/platform/sync/${run_id}`);
        setSyncOutput(state.output ?? '');
        if (state.status === 'done') {
          done = true;
          setSyncing(false);
          setSyncRunId('');
          load();
        } else if (state.status === 'failed' || state.status === 'stopped') {
          done = true;
          setSyncing(false);
          setSyncRunId('');
          if (state.status === 'failed') setSyncError(state.error ?? '同步失败');
          load();
        }
      }
    } catch (reason) {
      setSyncing(false);
      setSyncRunId('');
      setSyncError((reason as Error).message);
    }
  }

  async function stopSync() {
    if (!syncRunId) return;
    try {
      await api(`/api/platform/sync/${syncRunId}/stop`, { method: 'POST' });
    } catch (reason) {
      setSyncError((reason as Error).message);
    }
  }

  async function importMatch(match: PlatformMatch) {
    setImporting(match.match_id);
    setError('');
    try {
      const result = await api<{ replay_id: string }>('/api/platform/import', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ match_id: match.match_id }),
      });
      setMatches((current) => current.map((item) => item.match_id === match.match_id ? { ...item, imported: true } : item));
      openReplay(result.replay_id);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setImporting('');
    }
  }

  async function extract(match: PlatformMatch) {
    setExtracting(match.match_id);
    setError('');
    setCandidates([]);
    setCandidateMatch('');
    try {
      const result = await api<{ candidates: Candidate[] }>(`/api/platform/${match.match_id}/extract-insights`, { method: 'POST' });
      setCandidates(result.candidates ?? []);
      setCandidateMatch(match.match_id);
      setTimeout(() => candidatesRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 60);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setExtracting('');
    }
  }

  async function saveCandidate(candidate: Candidate) {
    setSaving(candidate.insight);
    setError('');
    try {
      await api('/api/insights', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          insight: candidate.insight,
          code: candidate.code ?? '',
          tags: candidate.tags ?? [],
          source: `平台对战#${candidateMatch}`,
          effect: candidate.effect ?? '',
          verify_plan: candidate.verify_plan ?? {},
        }),
      });
      setCandidates((current) => current.filter((item) => item.insight !== candidate.insight));
      onInsightSaved();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving('');
    }
  }

  function rejectCandidate(candidate: Candidate) {
    setCandidates((current) => current.filter((item) => item.insight !== candidate.insight));
  }

  async function removeMatch(match: PlatformMatch) {
    if (!window.confirm(`删除对战 #${match.match_id} 的记录？会同时移除本地回放文件和已导入的回放。`)) return;
    setError('');
    try {
      await api(`/api/platform/matches/${match.match_id}`, { method: 'DELETE' });
      setMatches((current) => current.filter((m) => m.match_id !== match.match_id));
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function saveReview(match: PlatformMatch, reviewed: boolean) {
    setSavingReview(match.match_id);
    setError('');
    try {
      await api(`/api/platform/matches/${match.match_id}/review`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ note: match.note ?? '', reviewed }),
      });
      setMatches((current) => current.map((m) => m.match_id === match.match_id ? { ...m, reviewed } : m));
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSavingReview('');
    }
  }

  const players = Array.from(new Set(matches.map((m) => m.our_player))).sort();
  const filtered = matches.filter((m) =>
    (!filterPlayer || m.our_player === filterPlayer) &&
    (!filterResult || m.our_result === filterResult)
  );
  const wins = filtered.filter((m) => m.our_result === 'win').length;
  const losses = filtered.filter((m) => m.our_result === 'lose').length;
  const draws = filtered.filter((m) => m.our_result === 'draw').length;
  const winRate = filtered.length ? ((wins / filtered.length) * 100).toFixed(1) : '0';

  return <section className="panel platform">
    <header className="panel-head">
      <h2><Crosshair size={18} />平台对战记录</h2>
      <div className="insights-head-actions">
        <span className="count">{matches.length} 场</span>
        {syncing && <button type="button" className="button" onClick={stopSync}>停止</button>}
        <button type="button" className={syncing ? 'button' : 'button primary'} disabled={syncing} onClick={syncNow}><Download size={15} />{syncing ? '同步中…' : '同步对战记录'}</button>
        <button type="button" className="button" onClick={load}><RefreshCw size={15} />刷新</button>
      </div>
    </header>

    {matches.length > 0 && <div className="platform-filters">
      <label className="compact">我方策略
        <select value={filterPlayer} onChange={(event) => setFilterPlayer(event.target.value)}>
          <option value="">全部</option>
          {players.map((player) => <option key={player} value={player}>{player}</option>)}
        </select>
      </label>
      <label className="compact">结果
        <select value={filterResult} onChange={(event) => setFilterResult(event.target.value)}>
          <option value="">全部</option>
          <option value="win">胜</option>
          <option value="lose">负</option>
          <option value="draw">平</option>
        </select>
      </label>
      <span className="platform-stats">共 {filtered.length} 场 · 胜 {wins} 负 {losses} 平 {draws} · 胜率 {winRate}%</span>
    </div>}

    {syncError && <p className="error" role="alert">{syncError}</p>}
    {syncing && <details className="sync-output" open>
      <summary>同步进度（进行中…）</summary>
      <pre tabIndex={0}>{syncOutput || '正在启动同步进程…'}</pre>
    </details>}

    {!available && loaded && !error && <p className="status">未找到平台对战目录：{root}。请先运行 platform_sync 同步官网对战记录。</p>}
    {available && loaded && !error && matches.length === 0 && <p className="status">目录里还没有对战记录（{root}）。同步后会出现在这里。</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {!loaded && !error && <p className="status">正在读取平台对战记录…</p>}

    {candidates.length > 0 && <div className="platform-candidates" ref={candidatesRef}>
      <header className="section-head"><h3>对局 #{candidateMatch} 的提炼候选</h3><span>逐条确认后入库到进化库</span></header>
      {candidates.map((candidate) => <article key={candidate.insight} className="insight-card">
        <header className="insight-card-head">
          <p style={{ flex: 1, margin: 0 }}>{candidate.insight}</p>
          <div className="candidate-actions">
            <button type="button" className="button primary" disabled={saving === candidate.insight}
              onClick={() => saveCandidate(candidate)}>
              {saving === candidate.insight ? '入库中…' : '入库'}
            </button>
            <button type="button" className="button quiet" disabled={saving === candidate.insight}
              onClick={() => rejectCandidate(candidate)}>拒绝</button>
          </div>
        </header>
        {candidate.tags.length > 0 && <div className="insight-tags">{candidate.tags.map((tag) => <span key={tag} className="tag">{tag}</span>)}</div>}
        {candidate.effect && <p className="insight-effect">{candidate.effect}</p>}
        {(candidate.verify_plan?.opponents || candidate.verify_plan?.observe || candidate.verify_plan?.pass_criteria) && <div className="verify-plan">
          {candidate.verify_plan.opponents && <span><b>对手</b>{candidate.verify_plan.opponents}</span>}
          {candidate.verify_plan.observe && <span><b>观察</b>{candidate.verify_plan.observe}</span>}
          {candidate.verify_plan.pass_criteria && <span><b>通过标准</b>{candidate.verify_plan.pass_criteria}</span>}
        </div>}
        {candidate.code && <details className="insight-code"><summary>查看代码片段</summary><pre tabIndex={0}>{candidate.code}</pre></details>}
      </article>)}
    </div>}

    {filtered.length > 0 && <div className="platform-list">
      {filtered.map((match) => {
        const ourIsRed = match.our_side === 'red';
        const ourDelta = eloDelta(ourIsRed ? match.elo?.red_delta : match.elo?.blue_delta);
        const redName = ourIsRed ? match.our_player : match.opponent;
        const blueName = ourIsRed ? match.opponent : match.our_player;
        return <div key={match.match_id} className="platform-row">
          <div className="platform-card">
            <div className="platform-versus">
              <div className="team-block red-team">
                <span className="team-mark" aria-hidden="true">R</span>
                <div className="team-detail">
                  <small className="legacy-team-label">RED COALITION</small>
                  <strong>{redName}{ourIsRed && <b className="own-side">我方</b>}</strong>
                </div>
              </div>
              <div className="match-center">
                <strong>VS</strong>
                <span className={`result-badge ${resultClass[match.our_result ?? ''] ?? ''}`}>{match.our_result_label}</span>
                <span className="match-time">{timeLabel(match.match_time)}</span>
              </div>
              <div className="team-block blue-team">
                <span className="team-mark" aria-hidden="true">B</span>
                <div className="team-detail">
                  <small className="legacy-team-label">BLUE COALITION</small>
                  <strong>{blueName}{!ourIsRed && <b className="own-side">我方</b>}</strong>
                </div>
              </div>
            </div>
            <div className="platform-meta">
              <div className="meta-col">
                <span>#{match.match_id}</span>
                <span>时长 {durationLabel(match.duration_s)}</span>
              </div>
              <div className="meta-col">
                <span>比分 {match.score ? `${match.score.red} : ${match.score.blue}` : '—'}</span>
              </div>
              <div className="meta-col">
                {ourDelta !== null && <span>ELO {ourDelta}</span>}
              </div>
            </div>
          </div>
          <aside className="platform-side">
            <button type="button" className={match.imported ? 'button' : 'button primary'} disabled={importing === match.match_id || !match.has_replay}
              title={match.has_replay ? undefined : '回放文件不存在，请先同步'} onClick={() => importMatch(match)}>
              {importing === match.match_id ? '导入中…' : match.imported ? '已导入' : '导入回放'}
            </button>
            <button type="button" className="button" disabled={extracting === match.match_id || !match.has_replay}
              title={match.has_replay ? undefined : '回放文件不存在，请先同步'} onClick={() => extract(match)}>
              <Sparkles size={14} />{extracting === match.match_id ? '观察中…' : 'AI 提炼'}
            </button>
            <button type="button" className="button" onClick={() => removeMatch(match)}>删除</button>
            <button type="button" className={match.reviewed ? 'button quiet on' : 'button quiet'} onClick={() => saveReview(match, !match.reviewed)}>
              {match.reviewed ? '已复盘' : '标记复盘'}
            </button>
          </aside>
        </div>;
      })}
    </div>}
    {filtered.length === 0 && matches.length > 0 && <p className="status">没有符合筛选条件的对战。</p>}

    <footer className="platform-hint">
      <BookOpenCheck size={14} /> 对战记录来自 platform_sync 下载到 {root} 的资料；AI 观察真实对局提炼的洞察，入库后会被「改进策略」当作进化参考。
    </footer>
  </section>;
}
