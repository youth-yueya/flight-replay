import { useEffect, useState } from 'react';
import { FolderOpen, Play, Swords, Trash2, Upload } from 'lucide-react';
import { api } from './replay';

type Score = { wins: number; losses: number; draws: number; win_rate: number | null; score_rate: number | null; valid_games: number };
type SideBreakdown = { completed: number; A_wins: number; B_wins: number; draws: number };
type EvalSummary = {
  requested?: number; completed?: number; status?: string;
  unique_trajectories?: number; imported_replays?: number;
  A?: Score; B?: Score;
  by_a_side?: { red?: SideBreakdown; blue?: SideBreakdown };
  strategies?: { A?: { name?: string }; B?: { name?: string } };
};
type EvalMatch = {
  round: number; a_side: string; status: string; outcome: string | null;
  a_remaining: number | null; b_remaining: number | null;
  steps: number | null; sim_time: number | null; wall_seconds: number | null;
  termination_reason: string | null;
  initial_fingerprint: string | null; trajectory_fingerprint: string | null;
  replay: string | null; replay_id?: string; error?: string;
};
type Evaluation = {
  id: string; name: string; strategy_a: string; strategy_b: string;
  rounds: number; status: string; summary: EvalSummary; matches: EvalMatch[];
  folder: string; created_at: string;
};
type EvaluationListItem = {
  id: string; name: string; strategy_a: string; strategy_b: string;
  rounds: number; status: string; summary: EvalSummary | null; created_at: string;
};
type Config = { python: string; host: string; port: number; python_ok: boolean; runner_ok: boolean };
type RunState = {
  status: string; folder: string | null; error: string | null; summary: EvalSummary | null;
  completed: number; rounds: number; evaluation_id?: string; imported_replays?: number;
};
type ActiveRun = {
  run_id: string | null;
  status?: string; folder?: string | null; error?: string | null;
  summary?: EvalSummary | null; completed?: number; rounds?: number;
};

const statusLabels: Record<string, string> = {
  completed: '完成', program_error: '程序错误', infrastructure_error: '基础设施错误',
  scoreboard_missing: '记分板缺失', scoreboard_invalid: '记分板无效',
  scoreboard_mismatch: '记分板不一致', wallclock_timeout: '墙钟超时',
  cancelled: '取消', not_run: '未运行', starting: '启动中', running: '运行中',
  importing: '导入中', done: '完成', failed: '失败',
};

function statusLabel(status: string) { return statusLabels[status] ?? status; }

function outcomeLabel(outcome: string | null) {
  if (outcome === 'A_win') return 'A 胜';
  if (outcome === 'B_win') return 'B 胜';
  if (outcome === 'draw') return '平局';
  return '—';
}

function pct(value: number | null | undefined) {
  return value == null ? '—' : `${(value * 100).toFixed(1)}%`;
}

function shortDate(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false });
}

export function Evaluation({ openReplay, onEloChanged }: { openReplay: (replayId: string) => void; onEloChanged?: () => void }) {
  const [list, setList] = useState<EvaluationListItem[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [detail, setDetail] = useState<Evaluation | null>(null);
  const [config, setConfig] = useState<Config>();
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [showImport, setShowImport] = useState(false);
  const [importPath, setImportPath] = useState('');
  const [showRun, setShowRun] = useState(false);
  const [runA, setRunA] = useState('');
  const [runB, setRunB] = useState('');
  const [runRounds, setRunRounds] = useState(20);
  const [runId, setRunId] = useState('');
  const [run, setRun] = useState<RunState>();

  function refreshList() {
    api<EvaluationListItem[]>('/api/evaluations').then(setList).catch(() => setList([]));
  }

  useEffect(() => {
    refreshList();
    api<Config>('/api/evaluations/config').then(setConfig).catch(() => setConfig(undefined));
  }, []);

  useEffect(() => {
    api<ActiveRun>('/api/evaluations/active-run')
      .then((active) => {
        if (active.run_id) {
          setRunId(active.run_id);
          setRun({
            status: active.status ?? 'running', folder: active.folder ?? null,
            error: active.error ?? null, summary: active.summary ?? null,
            completed: active.completed ?? 0, rounds: active.rounds ?? 0,
          });
          setShowRun(true);
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!selectedId) { setDetail(null); return; }
    api<Evaluation>(`/api/evaluations/${selectedId}`).then(setDetail).catch((reason) => setError(reason.message));
  }, [selectedId]);

  useEffect(() => {
    if (!runId) return;
    let timer: number | undefined;
    const poll = async () => {
      try {
        const state = await api<RunState>(`/api/evaluations/run/${runId}`);
        setRun(state);
        if (state.status === 'done') {
          if (timer) window.clearInterval(timer);
          refreshList();
          if (state.evaluation_id) setSelectedId(state.evaluation_id);
          onEloChanged?.();
          setRunId('');
        } else if (state.status === 'failed') {
          if (timer) window.clearInterval(timer);
        }
      } catch (reason) {
        setError((reason as Error).message);
        if (timer) window.clearInterval(timer);
      }
    };
    timer = window.setInterval(poll, 1000);
    void poll();
    return () => { if (timer) window.clearInterval(timer); };
  }, [runId]);

  async function doImport(path: string) {
    const result = await api<{ id: string }>('/api/evaluations/import', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path }),
    });
    setShowImport(false);
    setImportPath('');
    refreshList();
    setSelectedId(result.id);
    onEloChanged?.();
  }

  async function importFolder() {
    const path = importPath.trim();
    if (!path) return;
    setPending(true);
    setError('');
    try {
      await doImport(path);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setPending(false);
    }
  }

  async function pickFolder() {
    setPending(true);
    setError('');
    try {
      const result = await api<{ path: string | null }>('/api/evaluations/pick-folder', { method: 'POST' });
      if (result.path) {
        setImportPath(result.path);
        await doImport(result.path);
      }
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setPending(false);
    }
  }

  async function pickFile(side: 'A' | 'B') {
    setError('');
    try {
      const result = await api<{ path: string | null }>('/api/evaluations/pick-file', { method: 'POST' });
      if (result.path) {
        if (side === 'A') setRunA(result.path);
        else setRunB(result.path);
      }
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function startRun() {
    if (!runA.trim() || !runB.trim()) { setError('请填写策略 A 与 B 的路径。'); return; }
    setPending(true);
    setError('');
    try {
      const result = await api<{ run_id: string }>('/api/evaluations/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ a: runA.trim(), b: runB.trim(), rounds: runRounds }),
      });
      setRunId(result.run_id);
      setRun({ status: 'starting', folder: null, error: null, summary: null, completed: 0, rounds: runRounds });
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setPending(false);
    }
  }

  async function removeEvaluation(id: string) {
    if (!window.confirm('删除这次测评记录？（已导入的对局回放会保留）')) return;
    try {
      await api(`/api/evaluations/${id}`, { method: 'DELETE' });
      if (selectedId === id) { setSelectedId(''); setDetail(null); }
      refreshList();
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  const running = Boolean(runId);
  const selected = detail?.id === selectedId ? detail : null;
  const scoreA = selected?.summary.A;
  const scoreB = selected?.summary.B;

  return <section className="panel evaluation-panel">
    <header className="panel-head">
      <h2><Swords size={18} />策略测评</h2>
      <div className="version-actions">
        <button className="button" onClick={() => { setShowImport(!showImport); setShowRun(false); }}><FolderOpen size={15} />导入结果</button>
        <button className="button primary" onClick={() => { setShowRun(!showRun); setShowImport(false); }}><Play size={15} />发起测评</button>
      </div>
    </header>
    <div className="form">
      {showImport && <div className="evaluation-form">
        <label>测评结果目录
          <span className="directory-input">
            <input type="text" value={importPath} disabled={pending} placeholder="粘贴目录路径，或点「选择文件夹」" onChange={(event) => setImportPath(event.target.value)} />
            <button type="button" className="button" disabled={pending} onClick={pickFolder}><FolderOpen size={15} />选择文件夹</button>
          </span>
        </label>
        <div className="version-actions">
          <button className="button primary" disabled={pending || !importPath.trim()} onClick={importFolder}>{pending ? '导入中…' : '导入并生成汇总'}</button>
        </div>
      </div>}
      {showRun && <div className="evaluation-form">
        <label>策略 A（.py 或 .zip）
          <span className="directory-input">
            <input type="text" value={runA} disabled={running || pending} placeholder="选文件或粘贴路径" onChange={(event) => setRunA(event.target.value)} />
            <button type="button" className="button" disabled={running || pending} onClick={() => pickFile('A')}><Upload size={15} />选择文件</button>
          </span>
        </label>
        <label>策略 B（.py 或 .zip）
          <span className="directory-input">
            <input type="text" value={runB} disabled={running || pending} placeholder="选文件或粘贴路径" onChange={(event) => setRunB(event.target.value)} />
            <button type="button" className="button" disabled={running || pending} onClick={() => pickFile('B')}><Upload size={15} />选择文件</button>
          </span>
        </label>
        <label>局数（偶数）<input type="number" min={2} max={200} step={2} value={runRounds} disabled={running || pending} onChange={(event) => setRunRounds(Number(event.target.value))} /></label>
        {config && !running && (config.runner_ok
          ? <p className="form-hint">环境就绪，将用 bvr_env 官方 runner 后台运行对局（{config.host}:{config.port}，请确认 AFSIM mission 已启动）。</p>
          : <p className="error">{config.python_ok ? 'bvr_env 运行环境不可用（缺少 bvr_env 或 gymnasium）。' : '未找到 bvr_env 解释器；'}请在 data/bvr_checker_config.json 配置 python 路径后重试。</p>)}
        <div className="version-actions">
          <button className="button primary" disabled={pending || running} onClick={startRun}>开始测评</button>
          {running && <span className="form-hint" role="status">进行中… {run?.completed ?? 0} / {run?.rounds ?? runRounds} 局</span>}
        </div>
        {run && running && <div className="run-progress">
          <p className="form-hint">状态：{statusLabel(run.status)}</p>
          {run.error && <p className="error">{run.error}</p>}
          {run.folder && <p className="form-hint">结果目录：{run.folder}</p>}
        </div>}
      </div>}
      {error && <p className="error" role="alert">{error}</p>}
    </div>

    {list.length === 0 && <p className="status">还没有测评记录。点击「导入结果」加载 bvr_checker 的 evaluation 目录，或「发起测评」运行新对局。</p>}
    {list.length > 0 && <div className="evaluation-list">
      {list.map((item) => {
        const score = item.summary?.A;
        return <button key={item.id} className={item.id === selectedId ? 'evaluation-row selected' : 'evaluation-row'} onClick={() => setSelectedId(item.id)}>
          <span className="evaluation-row-name"><strong>{item.name}</strong><small>{shortDate(item.created_at)}</small></span>
          <span><small>完成</small><strong>{item.summary?.completed ?? '—'}/{item.rounds}</strong></span>
          <span><small>A 胜率</small><strong>{pct(score?.win_rate)}</strong></span>
          <span><small>A {item.strategy_a}</small><strong>{score ? `${score.wins}胜/${score.losses}负/${score.draws}平` : '—'}</strong></span>
          <Trash2 size={15} onClick={(event) => { event.stopPropagation(); void removeEvaluation(item.id); }} />
        </button>;
      })}
    </div>}

    {selected && <>
      <div className="evaluation-summary">
        <div className="metric"><Swords size={18} /><span><small>A · {selected.strategy_a}</small><strong>{scoreA ? `${scoreA.wins}胜 ${scoreA.losses}负 ${scoreA.draws}平` : '—'}</strong><em>胜率 {pct(scoreA?.win_rate)}</em></span></div>
        <div className="metric"><Swords size={18} /><span><small>B · {selected.strategy_b}</small><strong>{scoreB ? `${scoreB.wins}胜 ${scoreB.losses}负 ${scoreB.draws}平` : '—'}</strong><em>胜率 {pct(scoreB?.win_rate)}</em></span></div>
        <div className="metric"><Upload size={18} /><span><small>有效完成</small><strong>{selected.summary.completed ?? '—'}<em> / {selected.rounds} 局</em></strong></span></div>
        <div className="metric"><FolderOpen size={18} /><span><small>唯一轨迹 / 导入回放</small><strong>{selected.summary.unique_trajectories ?? '—'}<em> / {selected.summary.imported_replays ?? '—'}</em></strong></span></div>
      </div>
      {selected.summary.by_a_side && <div className="evaluation-sides">
        <p className="form-hint">A 执红：{selected.summary.by_a_side.red?.A_wins ?? 0} 胜 / {selected.summary.by_a_side.red?.B_wins ?? 0} 负 / {selected.summary.by_a_side.red?.draws ?? 0} 平</p>
        <p className="form-hint">A 执蓝：{selected.summary.by_a_side.blue?.A_wins ?? 0} 胜 / {selected.summary.by_a_side.blue?.B_wins ?? 0} 负 / {selected.summary.by_a_side.blue?.draws ?? 0} 平</p>
      </div>}
      <div className="table-wrap"><table className="eval-matches">
        <thead><tr>
          <th scope="col">局</th><th scope="col">A 侧</th><th scope="col">结果</th><th scope="col">剩余 A:B</th>
          <th scope="col">步数</th><th scope="col">仿真秒</th><th scope="col">轨迹指纹</th><th scope="col">复盘</th>
        </tr></thead>
        <tbody>{selected.matches.map((match) => <tr key={match.round} data-status={match.status}>
          <th scope="row">{match.round}</th>
          <td>{match.a_side === 'red' ? '红' : match.a_side === 'blue' ? '蓝' : '—'}</td>
          <td>{match.status === 'completed' ? outcomeLabel(match.outcome) : statusLabel(match.status)}</td>
          <td>{match.a_remaining == null ? '—' : `${match.a_remaining}:${match.b_remaining ?? '—'}`}</td>
          <td>{match.steps ?? '—'}</td>
          <td>{match.sim_time ?? '—'}</td>
          <td className="fingerprint">{match.trajectory_fingerprint ?? '—'}</td>
          <td>{match.replay_id
            ? <button className="button quiet" onClick={() => openReplay(match.replay_id!)}>复盘</button>
            : <span className="form-hint">无回放</span>}</td>
        </tr>)}</tbody>
      </table></div>
    </>}
  </section>;
}
