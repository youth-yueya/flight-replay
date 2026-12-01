import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { createRoot } from 'react-dom/client';
import {
  Activity, ArrowDownToLine, ArrowRight, ChevronDown, Crosshair, Database, FileText, FlaskConical,
  GitCompareArrows, Globe, Layers3, ListFilter, MessageSquareText, Pause, Play, Radio, RotateCcw,
  Shield, Swords, Target, Timer, Trash2, X,
} from 'lucide-react';
import { TrackCanvas } from './TrackCanvas';
import { EloHistory } from './EloHistory';
import { VersionComparison } from './VersionComparison';
import { Evaluation } from './Evaluation';
import { Insights } from './Insights';
import { Evolution } from './Evolution';
import { Platform } from './Platform';
import { ReplayCommentary } from './ReplayCommentary';
import { Notes } from './Notes';
import {
  api, clock, maneuverNames, pointAt, sideColors, sideName,
  type Coalition, type FlightEvent, type Replay, type Summary, type Track,
} from './replay';
import './styles.css';

type View = 'replay' | 'compare' | 'notes' | 'evaluate' | 'insights' | 'evolve' | 'platform';
type EventFilter = 'all' | 'launch' | 'maneuver' | 'track_end';
type ImportedReplay = Summary & Pick<Replay, 'mySide'>;
type EvalDetail = {
  evaluation: { id: string; name: string; strategy_a: string; strategy_b: string; rounds: number; status: string } | null;
  round: {
    round: number; a_side: string; outcome: string | null; a_remaining: number | null;
    b_remaining: number | null; steps: number | null; sim_time: number | null;
  } | null;
  elo: { A?: { before: number; after: number; delta: number }; B?: { before: number; after: number; delta: number } };
};

function evalOutcome(outcome: string | null) {
  if (outcome === 'A_win') return 'A 胜';
  if (outcome === 'B_win') return 'B 胜';
  if (outcome === 'draw') return '平局';
  return '—';
}

function eloDelta(delta: number) {
  return (delta >= 0 ? '+' : '') + delta.toFixed(1);
}

const sourceLabel: Record<string, string> = {
  import: '导入', platform: '平台对战', evaluation: '测评', demo: '演示',
};

function ImportDialog({ close, imported }: { close: () => void; imported: (replays: ImportedReplay[]) => void }) {
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [files, setFiles] = useState<File[]>([]);
  const [name, setName] = useState('');
  const [side, setSide] = useState('');
  const [progress, setProgress] = useState('');

  function fileName(file: File) {
    return file.name.replace(/(?:\.txt)?\.acmi$/i, '').slice(0, 80);
  }

  useEffect(() => {
    const dialog = document.querySelector<HTMLDialogElement>('.dialog');
    dialog?.showModal();
    return () => dialog?.close();
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const body = new FormData(event.currentTarget);
    setPending(true);
    setError('');
    const records: ImportedReplay[] = [];
    const failed: File[] = [];
    const errors: string[] = [];
    for (const [index, file] of files.entries()) {
      setProgress(`正在导入 ${index + 1} / ${files.length}`);
      body.set('file', file);
      body.set('name', files.length === 1 && name.trim() ? name : fileName(file));
      try {
        const { id, name: recordName, version, source, notes, mySide } = await api<Replay>('/api/replays', { method: 'POST', body });
        records.push({ id, name: recordName, version, source, notes, mySide });
      } catch (reason) {
        failed.push(file);
        errors.push(`${file.name}：${(reason as Error).message}`);
      }
    }
    setPending(false);
    setFiles(failed);
    setError(errors.join('\n'));
    setProgress(failed.length ? `本次已导入 ${records.length} 份，失败 ${failed.length} 份。` : '');
    imported(records);
    if (!failed.length) close();
  }

  return <dialog className="dialog" aria-labelledby="import-title" onCancel={(event) => {
    event.preventDefault();
    if (!pending) close();
  }}>
    <form onSubmit={submit}>
      <header className="panel-head"><h2 id="import-title">导入 ACMI 对局</h2><button type="button" className="icon-button" aria-label="关闭" title="关闭" disabled={pending} onClick={close}><X size={18} /></button></header>
      <div className="form">
        <label>对局文件<input type="file" accept=".acmi,.txt.acmi" multiple disabled={pending} onChange={(event) => {
          const selected = Array.from(event.target.files ?? []);
          setFiles(selected);
          setName(selected.length === 1 ? fileName(selected[0]) : '');
          setProgress('');
          setError('');
        }} /></label>
        {files.length === 1 && <label>对局名称<input maxLength={80} disabled={pending} value={name} placeholder={fileName(files[0])} onChange={(event) => setName(event.target.value)} /></label>}
        {files.length > 1 && <p className="form-hint">已选 {files.length} 份文件，对局名称取自各文件名。</p>}
        <label>策略<input name="version" required maxLength={24} defaultValue="V1.0" disabled={pending} /></label>
        <label>{files.length > 1 ? '这批对局的我方阵营' : '我方阵营'}<select name="my_side" value={side} disabled={pending} onChange={(event) => setSide(event.target.value)}>
          <option value="">暂不指定</option><option value="Enemies">红方</option><option value="Allies">蓝方</option>
        </select></label>
        {!side && <label>按我方专属呼号匹配（选填）<input name="my_callsign" maxLength={80} disabled={pending} aria-describedby="callsign-hint" />
          <small id="callsign-hint" className="form-hint">red_1、blue_1 等通用呼号只表示阵营。只有已确认属于我方的呼号才可用于匹配，留空则待确认。</small>
        </label>}
        {progress && <p className="form-hint" role="status">{progress}</p>}
        {error && <p className="error import-errors" role="alert">{error}</p>}
      </div>
      <footer><button type="button" className="button" onClick={close} disabled={pending}>关闭</button><button className="button primary" disabled={pending || !files.length}>{pending ? '导入中…' : `导入 ${files.length || ''} 份`}</button></footer>
    </form>
  </dialog>;
}

function AircraftRow({ track, time, selected, onSelect }: {
  track: Track;
  time: number;
  selected: boolean;
  onSelect: () => void;
}) {
  const point = pointAt(track, time);
  const color = track.coalition ? sideColors[track.coalition] : '#b4bdc9';
  return <button className={selected ? 'aircraft-row selected' : 'aircraft-row'} onClick={onSelect}>
    <i className="side-marker" style={{ background: color }} />
    <span className="aircraft-name"><strong>{track.name}</strong><small>{track.platform} · {sideName(track.coalition)}</small></span>
    {point ? <>
      <span><small>高度</small><strong>{Math.round(point.altitude).toLocaleString()} m</strong></span>
      <span><small>速度</small><strong>{point.speed === null ? '—' : `${Math.round(point.speed)} m/s`}</strong></span>
      <span><small>余弹</small><strong>{point.missileCount ?? '—'}</strong></span>
      <span className="maneuver-chip">{maneuverNames[point.maneuverType ?? ''] ?? point.maneuverType ?? '阶段未记录'}</span>
    </> : <span className="track-missing">此时段没有飞机位置记录</span>}
  </button>;
}

function EventRow({ event, tracks, active, seek }: {
  event: FlightEvent;
  tracks: Track[];
  active: boolean;
  seek: (time: number, trackId: string | null) => void;
}) {
  const track = event.trackId ? tracks.find((item) => item.id === event.trackId) : undefined;
  const color = track?.coalition ? sideColors[track.coalition] : '#d6b269';
  return <button className={active ? 'event active' : 'event'} onClick={() => seek(event.time, event.trackId)}>
    <time>{clock(event.time)}</time>
    <i style={{ background: color }} />
    <span><strong>{event.title}</strong><small>{event.detail}</small></span>
    <ArrowRight size={15} />
  </button>;
}

type ReplayLog = { filename: string; content: string };

function ReplayLogPanel({ replayId }: { replayId: string }) {
  const [log, setLog] = useState<ReplayLog | null | undefined>();
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    api<ReplayLog | null>(`/api/replays/${replayId}/log`, { signal: controller.signal })
      .then(setLog).catch((reason) => {
        if (!controller.signal.aborted) setError(reason.message);
      });
    return () => controller.abort();
  }, [replayId]);

  async function upload(file: File) {
    const body = new FormData();
    body.set('file', file);
    setPending(true);
    setError('');
    try {
      setLog(await api<ReplayLog>(`/api/replays/${replayId}/log`, { method: 'PUT', body }));
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setPending(false);
    }
  }

  return <div className="log-panel">
    <label className="log-upload">{log ? '替换日志' : '选择日志文件'}
      <input type="file" accept=".log,.txt,.json,.jsonl,.csv" disabled={pending || (log === undefined && !error)} onChange={(event) => {
        const file = event.currentTarget.files?.[0];
        event.currentTarget.value = '';
        if (file) void upload(file);
      }} />
    </label>
    {error && <p className="error" role="alert">{error}</p>}
    {pending && <p className="form-hint" role="status">正在保存日志…</p>}
    {log && <><strong className="log-name">{log.filename}</strong><pre tabIndex={0}>{log.content}</pre></>}
    {log === null && !pending && <p className="form-hint">此对局尚未关联原始日志。</p>}
  </div>;
}

function MatchTeam({ side, aircraft, mySide }: { side: NonNullable<Coalition>; aircraft: Track[]; mySide: Coalition }) {
  const red = side === 'Enemies';
  const roster = aircraft.filter((track) => track.coalition === side);
  const names = roster.map((track) => track.name).join(' · ');
  return <div className={`team-block ${red ? 'red-team' : 'blue-team'}`}>
    <span className="team-mark" aria-hidden="true">{red ? 'R' : 'B'}</span>
    <div className="team-detail">
      <small className="legacy-team-label">{red ? 'RED COALITION' : 'BLUE COALITION'}</small>
      <strong>{sideName(side)} <span className="team-count">· {roster.length} 机</span>{mySide === side && <b className="own-side">我方</b>}</strong>
      {names && <small className="team-roster" title={names}>{names}</small>}
    </div>
  </div>;
}

function App() {
  const [entries, setEntries] = useState<Summary[]>([]);
  const [selected, setSelected] = useState('');
  const [replay, setReplay] = useState<Replay>();
  const [view, setView] = useState<View>('replay');
  const [time, setTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [focused, setFocused] = useState<string | null>(null);
  const [trails, setTrails] = useState(true);
  const [targetLinks, setTargetLinks] = useState(true);
  const [filter, setFilter] = useState<EventFilter>('all');
  const [layout, setLayout] = useState(() => localStorage.getItem('replay-layout') === 'classic' ? 'classic' : 'balanced');
  const [inspector, setInspector] = useState<'events' | 'commentary' | 'log'>('events');
  const [sidePending, setSidePending] = useState(false);
  const [sideError, setSideError] = useState('');
  const [importNotice, setImportNotice] = useState('');
  const [showImport, setShowImport] = useState(false);
  const [showReplayList, setShowReplayList] = useState(false);
  const [error, setError] = useState('');
  const [evalDetail, setEvalDetail] = useState<EvalDetail | null>(null);
  const [insightsTick, setInsightsTick] = useState(0);
  const [eloTick, setEloTick] = useState(0);

  useEffect(() => {
    api<Summary[]>('/api/replays').then((records) => {
      setEntries(records);
      setSelected(records[0]?.id ?? '');
    }).catch((reason) => setError(reason.message));
  }, []);

  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    setError('');
    api<Replay>(`/api/replays/${selected}`, { signal: controller.signal }).then(setReplay).catch((reason) => {
      if (!controller.signal.aborted) setError(reason.message);
    });
    return () => controller.abort();
  }, [selected]);

  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    api<EvalDetail>(`/api/evaluations/by-replay/${selected}`, { signal: controller.signal })
      .then((detail) => { if (!controller.signal.aborted) setEvalDetail(detail.evaluation ? detail : null); })
      .catch(() => { if (!controller.signal.aborted) setEvalDetail(null); });
    return () => controller.abort();
  }, [selected]);

  const duration = replay?.duration ?? 0;
  useEffect(() => {
    if (!playing) return;
    let frame: number;
    let start = 0;
    let initial: number;
    const tick = (now: number) => {
      if (!start) { start = now; initial = time; }
      const next = Math.min(duration, initial + (now - start) * speed / 1000);
      setTime(next);
      if (next < duration) frame = requestAnimationFrame(tick);
      else setPlaying(false);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing, duration, speed]);

  function seek(seconds: number, trackId: string | null = null) {
    setPlaying(false);
    setTime(seconds);
    if (trackId) setFocused(trackId);
  }

  function selectReplay(id: string) {
    setPlaying(false);
    setTime(0);
    setFocused(null);
    setSideError('');
    setImportNotice('');
    setReplay(undefined);
    setSelected(id);
  }

  function openReplay(id: string) {
    selectReplay(id);
    setView('replay');
    api<Summary[]>('/api/replays').then(setEntries).catch(() => {});
  }

  async function saveSide(id: string, mySide: Coalition) {
    setSidePending(true);
    setSideError('');
    try {
      const saved = await api<{ mySide: Coalition }>(`/api/replays/${id}/perspective`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mySide }),
      });
      setReplay((current) => current?.id === id ? { ...current, ...saved } : current);
    } catch (reason) {
      setSideError((reason as Error).message);
    } finally {
      setSidePending(false);
    }
  }

  async function deleteReplay(id: string) {
    const target = entries.find((entry) => entry.id === id);
    if (!window.confirm(`删除对局「${target?.name ?? id}」？会同时删除它的原始日志和复盘笔记。`)) return;
    setError('');
    try {
      await api(`/api/replays/${id}`, { method: 'DELETE' });
      const remaining = entries.filter((entry) => entry.id !== id);
      setEntries(remaining);
      if (selected === id) {
        const next = remaining[0]?.id ?? '';
        setReplay(undefined);
        setSelected(next);
        if (!next) setView('replay');
      }
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  const ready = replay && replay.id === selected;
  const aircraft = ready ? replay.tracks.filter((track) => track.kind === 'aircraft') : [];
  const currentMissiles = ready ? replay.tracks.filter((track) =>
    track.kind === 'missile' && Boolean(pointAt(track, time)),
  ).length : 0;
  const eventSource = ready ? replay.events : undefined;
  const visibleEvents = useMemo(() => (eventSource ?? []).filter((event) => {
    if (filter === 'launch') return event.kind === 'launch';
    if (filter === 'maneuver') return event.kind === 'maneuver';
    if (filter === 'track_end') return event.kind === 'missile_end' || event.kind === 'track_end';
    return true;
  }).sort((a, b) => b.time - a.time), [eventSource, filter]);
  const currentEvent = visibleEvents.findIndex((event) => event.time <= time);

  return <>
    <header className="top">
      <div className="top-inner">
        <div className="brand"><span className="brand-icon"><Radio size={21} /></span><span>苍穹裁决<small>BVR MATCH REVIEW</small></span></div>
        <nav aria-label="工作区">
          {([
            { id: 'replay', label: '对局复盘', Icon: Crosshair },
            { id: 'compare', label: '策略对照', Icon: GitCompareArrows },
            { id: 'evaluate', label: '策略测评', Icon: Swords },
            { id: 'platform', label: '平台对战', Icon: Globe },
            { id: 'insights', label: '进化库', Icon: Database },
            { id: 'evolve', label: '改进策略', Icon: FlaskConical },
            { id: 'notes', label: '复盘笔记', Icon: FileText },
          ] as const).map(({ id, label, Icon }) =>
            <button key={id} aria-current={view === id ? 'page' : undefined} onClick={() => { setView(id); setPlaying(false); }}><Icon size={17} />{label}</button>)}
        </nav>
        <button className="button primary import" onClick={() => { setPlaying(false); setShowImport(true); }}><ArrowDownToLine size={17} />导入 ACMI</button>
      </div>
    </header>
    <main className={view === 'replay' ? `layout-${layout}` : undefined}>
      <div className="page-head">
        <div>
          <p className="eyebrow">TACTICAL DEBRIEF / LOCAL REPLAY</p>
          <h1>{view === 'replay' ? '2v2 对局复盘' : view === 'compare' ? '策略对照' : view === 'evaluate' ? '策略测评' : view === 'platform' ? '平台对战' : view === 'insights' ? '进化库' : view === 'evolve' ? '改进策略' : '复盘笔记'}</h1>
          {(view === 'replay' || view === 'notes') && ready && <p className="subtitle">{replay.name} <span>/</span> {replay.version} <span>/</span> {replay.title}</p>}
        </div>
        <div className="page-controls">
          {view === 'replay' && <label className="compact">布局<select value={layout} onChange={(event) => {
            const next = event.target.value === 'classic' ? 'classic' : 'balanced';
            setLayout(next);
            localStorage.setItem('replay-layout', next);
          }}><option value="balanced">新版</option><option value="classic">经典版</option></select></label>}
          {(view === 'replay' || view === 'notes') && <button type="button" className={showReplayList ? 'button on' : 'button'} aria-expanded={showReplayList} onClick={() => setShowReplayList(!showReplayList)}>
            对局记录 · {entries.length} 场 <ChevronDown size={14} />
          </button>}
          {(view === 'replay' || view === 'notes') && ready && <button className="icon-button danger" title="删除此对局" aria-label="删除此对局" onClick={() => deleteReplay(selected)}><Trash2 size={16} /></button>}
        </div>
      </div>
      {(view === 'replay' || view === 'notes') && showReplayList && <div className="replay-list">
        {entries.map((entry) => <button type="button" key={entry.id} className={selected === entry.id ? 'insight-row selected' : 'insight-row'} onClick={() => { selectReplay(entry.id); setShowReplayList(false); }}>
          <span className="insight-row-text">{entry.name} <small className="replay-version">{entry.version}</small></span>
          <span className="row-chip">{sourceLabel[entry.source] ?? entry.source}</span>
        </button>)}
      </div>}
      {(view === 'replay' || view === 'notes') && error && <p className="error status" role="alert">{error}</p>}
      {(view === 'replay' || view === 'notes') && !ready && !error && <p className="status">正在读取本地对局…</p>}
      <div style={view === 'compare' ? undefined : { display: 'none' }}>
        <VersionComparison onInsightSaved={() => setInsightsTick((tick) => tick + 1)} />
      </div>
      {view === 'compare' && <EloHistory refreshToken={eloTick} />}
      <div style={view === 'evaluate' ? undefined : { display: 'none' }}>
        <Evaluation openReplay={openReplay} onEloChanged={() => setEloTick((tick) => tick + 1)} />
      </div>
      <div style={view === 'insights' ? undefined : { display: 'none' }}>
        <Insights refreshToken={insightsTick} />
      </div>
      <div style={view === 'evolve' ? undefined : { display: 'none' }}>
        <Evolution />
      </div>
      <div style={view === 'platform' ? undefined : { display: 'none' }}>
        <Platform openReplay={openReplay} onInsightSaved={() => setInsightsTick((tick) => tick + 1)} />
      </div>
      {ready && <div style={view === 'notes' ? undefined : { display: 'none' }}>
        <Notes key={replay.id} replayId={replay.id} replayName={replay.name} />
      </div>}
      {ready && view === 'replay' && <>
        <section className="match-strip">
          <MatchTeam side="Enemies" aircraft={aircraft} mySide={replay.mySide} />
          <div className="match-center"><strong>VS</strong><span>{replay.referenceTime ? new Date(replay.referenceTime).toLocaleString('zh-CN', { timeZone: 'UTC', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }) + ' UTC' : 'ACMI 2.x'}</span></div>
          <MatchTeam side="Allies" aircraft={aircraft} mySide={replay.mySide} />
          <div className="match-meta"><span><Timer size={15} /> {clock(duration)} 对局记录</span><span><Layers3 size={15} /> {replay.sampleCount.toLocaleString()} 个状态点</span></div>
        </section>
        {evalDetail?.evaluation && evalDetail.round && <section className="eval-detail-strip" aria-label="对局详情">
          <span className="eval-detail-item"><small>评测</small><strong>{evalDetail.evaluation.name}</strong></span>
          <span className="eval-detail-item"><small>本局</small><strong>R{evalDetail.round.round} · A{evalDetail.round.a_side === 'red' ? '红' : '蓝'}</strong></span>
          <span className="eval-detail-item"><small>结果</small><strong>{evalOutcome(evalDetail.round.outcome)}</strong></span>
          <span className="eval-detail-item"><small>比分 A:B</small><strong>{evalDetail.round.a_remaining ?? '—'}:{evalDetail.round.b_remaining ?? '—'}</strong></span>
          <span className="eval-detail-item"><small>步数 / 仿真秒</small><strong>{evalDetail.round.steps ?? '—'} / {evalDetail.round.sim_time ?? '—'}</strong></span>
          {evalDetail.elo.A && evalDetail.elo.B && <span className="eval-detail-item elo">
            <small>本局 ELO</small><strong>A {eloDelta(evalDetail.elo.A.delta)} · B {eloDelta(evalDetail.elo.B.delta)}</strong>
          </span>}
        </section>}
        <div className="perspective">
          {importNotice && <span className="form-hint" role="status">{importNotice}</span>}
          {!replay.mySide && <span className="form-hint" id="perspective-hint">此局我方阵营待确认，请按对局记录选择。</span>}
          <label className="compact">我方阵营<select value={replay.mySide ?? ''} disabled={sidePending} aria-describedby={replay.mySide ? undefined : 'perspective-hint'} onChange={(event) => {
            void saveSide(replay.id, (event.target.value || null) as Coalition);
          }}><option value="">待确认</option><option value="Enemies">红方</option><option value="Allies">蓝方</option></select></label>
          {sideError && <span className="error" role="alert">{sideError}</span>}
        </div>
        <div className="metrics">
          <div className="metric"><Timer size={18} /><span><small>记录时长</small><strong>{clock(duration)}</strong></span></div>
          <div className="metric"><Shield size={18} /><span><small>飞机对象</small><strong>{replay.aircraftCount}<em> 架</em></strong></span></div>
          <div className="metric"><Target size={18} /><span><small>导弹航迹</small><strong>{replay.missileCount}<em> 条</em></strong></span></div>
          <div className="metric"><Activity size={18} /><span><small>机动阶段变化</small><strong>{replay.maneuverCount}<em> 次</em></strong></span></div>
        </div>
        <div className="workspace">
          <section className="panel replay-panel">
            <header className="panel-head">
              <h2><Crosshair size={18} /> 战术态势</h2>
              <div className="map-options">
                <button className={trails ? 'button quiet on' : 'button quiet'} aria-pressed={trails} onClick={() => setTrails(!trails)}><Layers3 size={15} />轨迹</button>
                <button className={targetLinks ? 'button quiet on' : 'button quiet'} aria-pressed={targetLinks} onClick={() => setTargetLinks(!targetLinks)}><Target size={15} />目标连线</button>
              </div>
            </header>
            <TrackCanvas key={replay.id} tracks={replay.tracks} time={time} focused={focused} trails={trails} targetLinks={targetLinks} />
            <div className="player">
              <div className="player-row">
                <button className="icon-button play" title={playing ? '暂停' : '播放'} aria-label={playing ? '暂停' : '播放'} disabled={!duration} onClick={() => { if (!playing && time >= duration) setTime(0); setPlaying(!playing); }}>{playing ? <Pause size={18} /> : <Play size={18} />}</button>
                <button className="icon-button" title="返回起点" aria-label="返回起点" onClick={() => seek(0)}><RotateCcw size={16} /></button>
                <output className="timer">{clock(time)} <span>/ {clock(duration)}</span></output>
                <span className="airborne"><i /> {currentMissiles} 枚导弹在记录中</span>
                <label className="rate"><span>速度</span><select aria-label="播放倍速" value={speed} onChange={(event) => setSpeed(Number(event.target.value))}>{[0.5, 1, 2, 4, 8, 12, 16, 20].map((rate) => <option key={rate} value={rate}>{rate}×</option>)}</select></label>
              </div>
              <input className="seek" type="range" aria-label="回放时间轴" min={0} max={duration} step={0.001} value={time} disabled={!duration} onChange={(event) => seek(Number(event.target.value))} />
              <div className="ticks">{[0, 0.25, 0.5, 0.75, 1].map((ratio) => <span key={ratio}>{clock(ratio * duration)}</span>)}</div>
            </div>
            <div className="aircraft-board">
              <header className="section-head"><h3>机组状态</h3><span>点击呼号可聚焦航迹</span></header>
              <div className="aircraft-table">
                {aircraft.map((track) => <AircraftRow key={track.id} track={track} time={time} selected={focused === track.id} onSelect={() => setFocused(focused === track.id ? null : track.id)} />)}
              </div>
            </div>
          </section>
          <aside className="panel inspector">
            <header className="panel-head inspector-head"><div className="inspector-views" role="group" aria-label="记录来源">
              <button className="button quiet" aria-pressed={inspector === 'events'} onClick={() => setInspector('events')}><ListFilter size={15} />对局事件</button>
              <button className="button quiet" aria-pressed={inspector === 'commentary'} onClick={() => setInspector('commentary')}><MessageSquareText size={15} />解说工作台</button>
              <button className="button quiet" aria-pressed={inspector === 'log'} onClick={() => setInspector('log')}><FileText size={15} />原始日志</button>
            </div>{inspector === 'events' && <span className="count">{visibleEvents.length} 条 · 最新在前</span>}</header>
            {inspector === 'commentary' && <ReplayCommentary key={replay.id} replay={replay} time={time} playing={playing} seek={seek} />}
            {inspector === 'log' && <ReplayLogPanel key={replay.id} replayId={replay.id} />}
            {inspector === 'events' && <>
            <div className="event-filters" role="group" aria-label="事件筛选">
              {([
                { id: 'all', label: '全部' },
                { id: 'launch', label: '发射' },
                { id: 'maneuver', label: '机动' },
                { id: 'track_end', label: '航迹结束' },
              ] as const).map((item) =>
                <button key={item.id} className={filter === item.id ? 'filter active' : 'filter'} aria-pressed={filter === item.id} onClick={() => setFilter(item.id)}>{item.label}</button>)}
            </div>
            <div className="events" key={`${replay.id}-${filter}`}>
              {!visibleEvents.length && <p className="status">此筛选条件下暂无事件。</p>}
              {visibleEvents.map((event, index) => <EventRow key={`${event.trackId}-${event.time}-${index}`} event={event} tracks={replay.tracks} active={index === currentEvent} seek={seek} />)}
            </div>
            <div className="missile-summary">
              <h3>导弹记录 <span>{replay.missileCount} 条航迹</span></h3>
              {replay.tracks.filter((track) => track.kind === 'missile').map((track) => {
                const point = pointAt(track, time);
                const tint = track.coalition ? sideColors[track.coalition] : '#aeb9c6';
                return <button key={track.id} className={focused === track.id ? 'missile-row selected' : 'missile-row'} onClick={() => setFocused(focused === track.id ? null : track.id)}>
                  <i style={{ background: tint }} /><span>{track.name}</span><small>{point ? '记录中' : time > track.endTime ? '航迹已结束' : '尚未出现'}</small>
                </button>;
              })}
            </div>
            </>}
          </aside>
        </div>
        <div className="footnote"><span>事件根据 ACMI 对象和机动字段生成。</span><span>{replay.trackedAtEnd}/{replay.aircraftCount} 架飞机在记录末段仍有位置数据</span></div>
      </>}
    </main>
    {showImport && <ImportDialog close={() => setShowImport(false)} imported={(records) => {
      const latest = records.at(-1);
      if (!latest) return;
      setEntries((current) => [...records.slice().reverse(), ...current]);
      selectReplay(latest.id);
      const pendingCount = records.filter((record) => !record.mySide).length;
      if (records.length > 1 && pendingCount) setImportNotice(`本次导入有 ${pendingCount} 局待确认阵营。`);
      setView('replay');
    }} />}
  </>;
}

createRoot(document.getElementById('root')!).render(<App />);
