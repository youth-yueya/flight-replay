import { useEffect, useRef, useState, type ChangeEvent, type MouseEvent } from 'react';
import { ChartNoAxesCombined, ChevronDown, Download, Upload } from 'lucide-react';
import { api } from './replay';

type VersionPoint = { match_id: string; match_no: number; elo_before: number | null; elo_after: number };
type VersionSeries = { version: string; points: VersionPoint[] };
type MatchupPoint = { round: number; elo_before: number | null; elo_after: number };
type MatchupSeries = { version: string; points: MatchupPoint[] };
type Matchup = {
  id: string; name: string; strategy_a: string; strategy_b: string;
  rounds: number; created_at: string; series: MatchupSeries[];
};
type PlatformPoint = { match_id: string; match_time: string | null; elo_before: number | null; elo_after: number; opponent: string; result: string | null };
type PlatformSeries = { player: string; points: PlatformPoint[] };
type ChartPoint = { x: number; elo_before: number | null; elo_after: number };
type ChartSeries = { version: string; points: ChartPoint[] };
type Hit = {
  version: string; x: number; elo_before: number | null; elo_after: number;
  sx: number; sy: number; color: string;
};
type ImportReport = { inserted: number; duplicates: number; failed: number; errors: { line: number; message: string }[] };
type Mode = 'matchup' | 'version' | 'platform';

const colors = ['#65dcc4', '#7fb2ff', '#eebd73', '#c3a2fa', '#fb9caf', '#b5d984'];
const number = new Intl.NumberFormat('zh-CN', { maximumSignificantDigits: 16 });
const axisNumber = new Intl.NumberFormat('zh-CN', { notation: 'compact', maximumFractionDigits: 3 });
const deltaNumber = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 6, signDisplay: 'exceptZero' });
const template = 'data:text/csv;charset=utf-8,' + encodeURIComponent('version,match_id,match_no,elo_after,elo_before\r\n');

function createdLabel(iso: string) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
}

function EloChart({ series, visible, round, maxRound, xLabel }: {
  series: ChartSeries[];
  visible: (version: string) => boolean;
  round: number;
  maxRound: number;
  xLabel: string;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const hitsRef = useRef<Hit[]>([]);
  const [hover, setHover] = useState<Hit | null>(null);

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) return;

    function draw() {
      const { width, height } = canvas!.getBoundingClientRect();
      if (!width || !height) return;
      const ratio = window.devicePixelRatio || 1;
      canvas!.width = Math.round(width * ratio);
      canvas!.height = Math.round(height * ratio);
      ctx!.setTransform(ratio, 0, 0, ratio, 0, 0);
      hitsRef.current = paintChart(ctx!, width, height, series, visible, round, maxRound, xLabel);
    }

    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(canvas);
    return () => observer.disconnect();
  }, [series, visible, round, maxRound, xLabel]);

  function onMove(event: MouseEvent<HTMLDivElement>) {
    const canvas = ref.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const mx = event.clientX - rect.left;
    const my = event.clientY - rect.top;
    let best: Hit | null = null;
    let bestDistance = Infinity;
    for (const hit of hitsRef.current) {
      const distance = (hit.sx - mx) ** 2 + (hit.sy - my) ** 2;
      if (distance < bestDistance) { bestDistance = distance; best = hit; }
    }
    setHover(best && bestDistance <= 24 * 24 ? best : null);
  }

  return <div className="elo-canvas-wrap" onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
    <canvas ref={ref} className="elo-canvas" role="img" aria-label="赛后 Elo 折线图，精确数值见下方明细" />
    {hover && <div className="elo-tooltip" style={{ left: hover.sx, top: hover.sy, borderColor: hover.color }}>
      <strong>{hover.version}</strong>
      <span>第 {hover.x} 局</span>
      <span>Elo {number.format(hover.elo_after)}</span>
      {hover.elo_before != null && <span className="elo-tooltip-delta">{deltaNumber.format(hover.elo_after - hover.elo_before)}</span>}
    </div>}
  </div>;
}

function paintChart(
  ctx: CanvasRenderingContext2D, width: number, height: number, series: ChartSeries[],
  visible: (version: string) => boolean, round: number, maxRound: number, xLabel: string,
): Hit[] {
  const hits: Hit[] = [];
  const values = series.filter((line) => visible(line.version)).flatMap((line) => line.points);
  if (!values.length) return hits;
  let low = Infinity;
  let high = -Infinity;
  for (const point of values) {
    low = Math.min(low, point.elo_after);
    high = Math.max(high, point.elo_after);
  }
  const step = 10 ** Math.floor(Math.log10(Math.max(0.01, (high - low) / 4)));
  const interval = Math.ceil(Math.max(0.01, (high - low) / 4) / step) * step;
  const min = Math.floor(low / interval) * interval - interval;
  const max = Math.ceil(high / interval) * interval + interval;
  const yTicks = Array.from({ length: Math.round((max - min) / interval) + 1 }, (_, tick) => min + tick * interval);
  const yLabels = yTicks.map((value) => new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 }).format(value));
  ctx.font = '12px system-ui, sans-serif';
  const left = Math.max(48, ...yLabels.map((label) => ctx.measureText(label).width + 16));
  const right = width - 36, top = 30, bottom = height - 50;
  const x = (v: number) => maxRound === 1 ? (left + right) / 2 : left + (v - 1) * (right - left) / (maxRound - 1);
  const y = (value: number) => bottom - (value - min) * (bottom - top) / (max - min);

  function line(x1: number, y1: number, x2: number, y2: number) {
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
  }

  ctx.fillStyle = '#a0adbb';
  ctx.fillText('赛后 Elo', left, 17);
  ctx.strokeStyle = '#2b3743';
  ctx.textAlign = 'right';
  yTicks.forEach((value, tick) => {
    line(left, y(value), right, y(value));
    ctx.fillText(yLabels[tick], left - 8, y(value) + 4);
  });
  ctx.textAlign = 'center';
  const divisions = Math.min(maxRound - 1, Math.max(1, Math.floor((right - left) / 72)));
  const ticks = divisions ? Array.from({ length: divisions + 1 }, (_, i) => 1 + Math.round(i * (maxRound - 1) / divisions)) : [1];
  for (const value of ticks) ctx.fillText(axisNumber.format(value), x(value), bottom + 18);
  ctx.fillText(xLabel, (left + right) / 2, height - 10);
  ctx.strokeStyle = '#718091';
  ctx.setLineDash([4, 5]);
  line(x(round), top, x(round), bottom);
  ctx.setLineDash([]);

  series.forEach((item, index) => {
    if (!visible(item.version)) return;
    ctx.strokeStyle = ctx.fillStyle = colors[index % colors.length];
    ctx.lineWidth = 2;
    ctx.beginPath();
    let previous = 0;
    for (const point of item.points) {
      const coordinates = [x(point.x), y(point.elo_after)] as const;
      if (previous && point.x === previous + 1) ctx.lineTo(...coordinates);
      else ctx.moveTo(...coordinates);
      previous = point.x;
    }
    ctx.stroke();
    item.points.forEach((point, pointIndex) => {
      const hasNeighbor = item.points[pointIndex - 1]?.x === point.x - 1 ||
        item.points[pointIndex + 1]?.x === point.x + 1;
      const sx = x(point.x);
      const sy = y(point.elo_after);
      hits.push({
        version: item.version, x: point.x,
        elo_before: point.elo_before, elo_after: point.elo_after,
        sx, sy, color: colors[index % colors.length],
      });
      if (hasNeighbor && point.x !== round) return;
      ctx.beginPath();
      ctx.arc(sx, sy, point.x === round ? 4 : 2.5, 0, 2 * Math.PI);
      ctx.fill();
    });
  });
  return hits;
}

export function EloHistory({ refreshToken }: { refreshToken?: number }) {
  const [mode, setMode] = useState<Mode>('matchup');
  const [matchups, setMatchups] = useState<Matchup[]>([]);
  const [versions, setVersions] = useState<VersionSeries[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  const [importing, setImporting] = useState(false);
  const [report, setReport] = useState<ImportReport>();
  const [matchupId, setMatchupId] = useState('');
  const [selected, setSelected] = useState<string[]>([]);
  const [platformSeries, setPlatformSeries] = useState<PlatformSeries[]>([]);
  const [platformSelected, setPlatformSelected] = useState<string[]>([]);
  const [platformLegendOpen, setPlatformLegendOpen] = useState(false);
  const [round, setRound] = useState<number>();
  const [roundDraft, setRoundDraft] = useState<string>();
  const input = useRef<HTMLInputElement>(null);

  function load() {
    setLoading(true);
    setError('');
    api<{ matchups: Matchup[] }>('/api/elo/matchups')
      .then((result) => {
        setMatchups(result.matchups);
        setMatchupId((current) => current || result.matchups[0]?.id || '');
      })
      .catch(() => setMatchups([]));
    api<{ series: VersionSeries[] }>('/api/elo/history')
      .then((result) => setVersions(result.series))
      .catch(() => setVersions([]))
      .finally(() => setLoading(false));
    api<{ players: string[]; series: PlatformSeries[] }>('/api/platform/elo-trend')
      .then((result) => setPlatformSeries(result.series ?? []))
      .catch(() => setPlatformSeries([]));
  }

  useEffect(load, [reload, refreshToken]);

  async function importFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = '';
    if (!file) return;
    setImporting(true);
    setError('');
    setReport(undefined);
    try {
      const body = new FormData();
      body.append('file', file);
      const result = await api<ImportReport>('/api/elo/import', { method: 'POST', body });
      setReport(result);
      if (result.inserted) setReload((current) => current + 1);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setImporting(false);
    }
  }

  function refreshHistory() {
    setLoading(true);
    setError('');
    setReload((current) => current + 1);
  }

  const matchup = matchups.find((item) => item.id === matchupId) ?? matchups[0];
  const matchupSeries: ChartSeries[] = (matchup?.series ?? []).map((series) => ({
    version: series.version,
    points: series.points.map((point) => ({ x: point.round, elo_before: point.elo_before, elo_after: point.elo_after })),
  }));
  const matchupMaxRound = matchupSeries.reduce((latest, series) => Math.max(latest, series.points.at(-1)?.x ?? 1), 1);

  const versionVisible = (version: string) => selected.includes(version);
  const versionSeries: ChartSeries[] = versions.map((series) => ({
    version: series.version,
    points: series.points.map((point) => ({ x: point.match_no, elo_before: point.elo_before, elo_after: point.elo_after })),
  }));
  const displayedVersions = versions.filter((series) => versionVisible(series.version));
  const versionMaxRound = versionSeries
    .filter((series) => versionVisible(series.version))
    .reduce((latest, series) => Math.max(latest, series.points.at(-1)?.x ?? 1), 1);

  const platformVisible = (player: string) => platformSelected.includes(player);
  const platformChartSeries: ChartSeries[] = platformSeries.map((series) => ({
    version: series.player,
    points: series.points.map((point, index) => ({ x: index + 1, elo_before: point.elo_before, elo_after: point.elo_after })),
  }));
  const displayedPlatform = platformSeries.filter((series) => platformVisible(series.player));
  const platformMaxRound = platformChartSeries
    .filter((series) => platformVisible(series.version))
    .reduce((latest, series) => Math.max(latest, series.points.at(-1)?.x ?? 1), 1);

  const chartSeries = mode === 'matchup' ? matchupSeries : versionSeries;
  const chartVisible = mode === 'matchup' ? () => true : versionVisible;
  const maxRound = mode === 'matchup' ? matchupMaxRound : mode === 'version' ? versionMaxRound : platformMaxRound;
  const selectedRound = Math.min(round ?? maxRound, maxRound);

  function commitRound() {
    if (roundDraft === undefined) return;
    const value = Number(roundDraft);
    if (roundDraft.trim() && Number.isInteger(value)) setRound(Math.max(1, Math.min(value, maxRound)));
    setRoundDraft(undefined);
  }

  return <section className="panel elo-panel" aria-labelledby="elo-heading">
    <header className="panel-head">
      <h2 id="elo-heading"><ChartNoAxesCombined size={18} /> Elo 趋势</h2>
      <div className="elo-actions">
        <a className="button quiet" href={template} download="elo-template.csv"><Download size={15} />CSV 模板</a>
        <input ref={input} type="file" accept=".csv,text/csv" hidden aria-label="Elo 评分 CSV" onChange={importFile} />
        <button className="button primary" type="button" disabled={loading || importing} onClick={() => input.current?.click()}>
          <Upload size={15} />{importing ? '导入中…' : '导入评分'}
        </button>
      </div>
    </header>

    <div className="elo-mode" role="group" aria-label="分组方式">
      <button className={mode === 'matchup' ? 'filter active' : 'filter'} aria-pressed={mode === 'matchup'} onClick={() => setMode('matchup')}>按比赛</button>
      <button className={mode === 'version' ? 'filter active' : 'filter'} aria-pressed={mode === 'version'} onClick={() => setMode('version')}>按策略</button>
      <button className={mode === 'platform' ? 'filter active' : 'filter'} aria-pressed={mode === 'platform'} onClick={() => setMode('platform')}>平台 Elo</button>
    </div>

    {error && <div className="elo-message error" role="alert">
      <p>{error}</p>
      <button className="button quiet" type="button" onClick={refreshHistory}>重新读取评分</button>
    </div>}
    {report && <div className="elo-message" role="status">
      <p>新增 {report.inserted} 条 · 重复 {report.duplicates} 条 · 失败 {report.failed} 条</p>
      {report.errors.length > 0 && <ul>{report.errors.map((item) => <li key={item.line}>第 {item.line} 行 · {item.message}</li>)}</ul>}
      {report.failed > report.errors.length && <p>其余 {report.failed - report.errors.length} 条错误未展开。</p>}
    </div>}
    {loading && <p className="status">正在读取评分记录…</p>}

    {!loading && !error && mode === 'matchup' && matchups.length === 0 && <p className="status">还没有比赛记录。先在「策略测评」跑一次对局，这里就能按比赛查看双方 Elo。</p>}
    {!loading && !error && mode === 'version' && versions.length === 0 && <p className="status">还没有评分记录。可导入逐局 Elo CSV，或在「策略测评」跑对局后按策略查看。</p>}
    {!loading && !error && mode === 'platform' && platformSeries.length === 0 && <p className="status">平台对战目录里还没有带 ELO 的对战记录，先在「平台对战」同步官网记录。</p>}

    {mode === 'matchup' && matchups.length > 0 && <>
      <label className="compact elo-matchup">
        比赛<select value={matchup?.id ?? ''} onChange={(event) => { setMatchupId(event.target.value); setRound(undefined); }}>
          {matchups.map((item) => <option key={item.id} value={item.id}>{item.name} · {createdLabel(item.created_at)}</option>)}
        </select>
      </label>
      <p className="form-hint">{matchup ? `${matchup.strategy_a}（${colors[0]}） vs ${matchup.strategy_b}（${colors[1]}） · 有效完成 ${matchupMaxRound} 局` : ''}</p>
      <EloChart series={matchupSeries} visible={chartVisible} round={selectedRound} maxRound={matchupMaxRound} xLabel="该场比赛局数" />
      <div className="elo-round">
        <label htmlFor="elo-round">第 <strong>{selectedRound}</strong> 局</label>
        <input id="elo-round" type="range" min={1} max={matchupMaxRound} value={selectedRound} disabled={matchupMaxRound === 1} onChange={(event) => {
          setRoundDraft(undefined);
          setRound(Number(event.target.value));
        }} />
        <input type="number" aria-label="输入局号" min={1} max={matchupMaxRound} step={1} value={roundDraft ?? selectedRound}
          onChange={(event) => setRoundDraft(event.target.value)}
          onBlur={commitRound}
          onKeyDown={(event) => {
            if (event.key === 'Enter') commitRound();
            if (event.key === 'Escape') setRoundDraft(undefined);
          }} />
      </div>
      <div className="table-wrap"><table className="elo-detail">
        <thead><tr><th scope="col">策略</th><th scope="col">局号</th><th scope="col">赛后 Elo</th><th scope="col">本局涨跌</th></tr></thead>
        <tbody>{matchupSeries.map((series) => {
          const point = series.points.find((item) => item.x === selectedRound);
          const previous = series.points.find((item) => item.x === selectedRound - 1);
          const before = point?.elo_before ?? (previous?.x === selectedRound - 1 ? previous.elo_after : undefined);
          const delta = point && before !== undefined ? point.elo_after - before : undefined;
          return <tr key={series.version}>
            <th scope="row">{series.version}</th>
            <td>{point ? `R${point.x}` : '—'}</td>
            <td>{point ? number.format(point.elo_after) : '—'}</td>
            <td>{delta === undefined ? '—' : deltaNumber.format(delta)}</td>
          </tr>;
        })}</tbody>
      </table></div>
    </>}

    {mode === 'version' && versions.length > 0 && <>
      <div className="elo-legend" role="group" aria-label="显示的策略">
        {versions.map((series, index) => <label key={series.version}>
          <input type="checkbox" checked={versionVisible(series.version)} onChange={() => {
            setSelected((current) => current.includes(series.version) ? current.filter((version) => version !== series.version) : [...current, series.version]);
          }} />
          <i style={{ background: colors[index % colors.length] }} />
          {series.version}
        </label>)}
      </div>
      {displayedVersions.length > 0 ? <>
        <EloChart series={versionSeries} visible={versionVisible} round={selectedRound} maxRound={versionMaxRound} xLabel="各策略累计计分局数" />
        <div className="elo-round">
          <label htmlFor="elo-round">第 <strong>{selectedRound}</strong> 局</label>
          <input id="elo-round" type="range" min={1} max={versionMaxRound} value={selectedRound} disabled={versionMaxRound === 1} onChange={(event) => {
            setRoundDraft(undefined);
            setRound(Number(event.target.value));
          }} />
          <input type="number" aria-label="输入计分局数" min={1} max={versionMaxRound} step={1} value={roundDraft ?? selectedRound}
            onChange={(event) => setRoundDraft(event.target.value)}
            onBlur={commitRound}
            onKeyDown={(event) => {
              if (event.key === 'Enter') commitRound();
              if (event.key === 'Escape') setRoundDraft(undefined);
            }} />
        </div>
        <div className="table-wrap"><table className="elo-detail">
          <thead><tr><th scope="col">策略</th><th scope="col">对局编号</th><th scope="col">赛后 Elo</th><th scope="col">本局涨跌</th></tr></thead>
          <tbody>{displayedVersions.map((series) => {
            const index = series.points.findIndex((point) => point.match_no === selectedRound);
            const point = series.points[index];
            const previous = series.points[index - 1];
            const before = point?.elo_before ?? (previous?.match_no === selectedRound - 1 ? previous.elo_after : undefined);
            const delta = point && before !== undefined ? point.elo_after - before : undefined;
            return <tr key={series.version}>
              <th scope="row">{series.version}</th>
              <td>{point?.match_id ?? '暂无记录'}</td>
              <td>{point ? number.format(point.elo_after) : '—'}</td>
              <td>{delta === undefined ? '—' : deltaNumber.format(delta)}</td>
            </tr>;
          })}</tbody>
        </table></div>
      </> : <p className="status">勾选一个策略以查看曲线。</p>}
    </>}

    {mode === 'platform' && platformSeries.length > 0 && <>
      <div className="elo-legend-toggle">
        <button type="button" className={platformLegendOpen ? 'button on' : 'button'} aria-expanded={platformLegendOpen} onClick={() => setPlatformLegendOpen(!platformLegendOpen)}>
          选择平台策略 {platformSelected.length > 0 ? `· 已选 ${platformSelected.length}` : ''} <ChevronDown size={14} />
        </button>
      </div>
      {platformLegendOpen && <div className="replay-list">
        {platformSeries.map((series, index) => <button type="button" key={series.player} className={platformVisible(series.player) ? 'insight-row selected' : 'insight-row'} onClick={() => {
          setPlatformSelected((current) => current.includes(series.player) ? current.filter((player) => player !== series.player) : [...current, series.player]);
        }}>
          <i className="elo-dot" style={{ background: colors[index % colors.length] }} />
          <span className="insight-row-text">{series.player}</span>
          {platformVisible(series.player) && <span className="row-chip">已选</span>}
        </button>)}
      </div>}
      {displayedPlatform.length > 0 ? <>
        <EloChart series={platformChartSeries} visible={platformVisible} round={selectedRound} maxRound={platformMaxRound} xLabel="平台累计场次（按时间先后）" />
        <div className="elo-round">
          <label htmlFor="elo-round">第 <strong>{selectedRound}</strong> 场</label>
          <input id="elo-round" type="range" min={1} max={platformMaxRound} value={selectedRound} disabled={platformMaxRound === 1} onChange={(event) => {
            setRoundDraft(undefined);
            setRound(Number(event.target.value));
          }} />
          <input type="number" aria-label="输入场次序号" min={1} max={platformMaxRound} step={1} value={roundDraft ?? selectedRound}
            onChange={(event) => setRoundDraft(event.target.value)}
            onBlur={commitRound}
            onKeyDown={(event) => {
              if (event.key === 'Enter') commitRound();
              if (event.key === 'Escape') setRoundDraft(undefined);
            }} />
        </div>
        <div className="table-wrap"><table className="elo-detail">
          <thead><tr><th scope="col">策略</th><th scope="col">场次</th><th scope="col">对手</th><th scope="col">结果</th><th scope="col">赛后 Elo</th></tr></thead>
          <tbody>{displayedPlatform.map((series) => {
            const point = series.points[selectedRound - 1];
            return <tr key={series.player}>
              <th scope="row">{series.player}</th>
              <td>{point ? `#${point.match_id}` : '—'}</td>
              <td>{point?.opponent ?? '—'}</td>
              <td>{point ? (point.result === 'win' ? '胜' : point.result === 'lose' ? '负' : point.result === 'draw' ? '平' : '—') : '—'}</td>
              <td>{point ? number.format(point.elo_after) : '—'}</td>
            </tr>;
          })}</tbody>
        </table></div>
      </> : <p className="status">勾选一个平台策略以查看曲线。</p>}
    </>}
  </section>;
}
