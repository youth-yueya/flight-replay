import { useEffect, useState } from 'react';
import { Archive, Check, ChevronRight, GitCompareArrows, Lightbulb, Plus, Sparkles, X } from 'lucide-react';
import { api } from './replay';

type ModelStatus = { configured: boolean; model: string };
type Report = { resultChange: string; changes: string[]; attributionEvidence: string[] };
type InsightCandidate = { insight: string; code: string; tags: string[]; effect: string; verify_plan: { opponents?: string; observe?: string; pass_criteria?: string } };
type Decision = 'saved' | 'skipped';

const ACCEPT = '.zip,.py,.md,.txt,.json,.yaml,.yml,.toml,.cfg,.ini,.sh,.ps1,.ts,.tsx,.js,.jsx,.c,.h,.cpp,.hpp,.cs,.java,.go,.rs,.rb,.php,.sql';
const MAX_TOTAL = 200 * 1024;

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function SourceSlot({ title, files, disabled, onSelect }: {
  title: string;
  files: File[];
  disabled: boolean;
  onSelect: (files: File[]) => void;
}) {
  const total = files.reduce((sum, file) => sum + file.size, 0);
  const over = total > MAX_TOTAL;
  return <div className="version-slot">
    <div className="version-slot-head">
      <strong>{title}</strong>
      {files.length > 0 && <span className="version-slot-status">{files.length} 个文件 · {formatSize(total)}</span>}
      {over && <span className="version-slot-status missing">超出大小上限</span>}
    </div>
    <div className="version-slot-body">
      <label>上传源码文件（可多选）
        <input type="file" multiple accept={ACCEPT} disabled={disabled} onChange={(event) => {
          onSelect(Array.from(event.target.files ?? []));
        }} />
      </label>
      {files.length > 0 && <ul className="source-file-list">
        {files.map((file) => <li key={`${file.name}-${file.size}`}>{file.name}<small>{formatSize(file.size)}</small></li>)}
      </ul>}
      {over && <p className="error" role="alert">所选源码总大小超过 {formatSize(MAX_TOTAL)}，请减少文件。</p>}
    </div>
  </div>;
}

function CandidateCard({ item, decision, saving, onSave, onSkip }: {
  item: InsightCandidate;
  decision?: Decision;
  saving: boolean;
  onSave: () => void;
  onSkip: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  return <article className={decision ? 'candidate-card done' : 'candidate-card'}>
    <button type="button" className="candidate-summary" onClick={() => setExpanded(!expanded)} aria-expanded={expanded}>
      <ChevronRight size={14} className={expanded ? 'chevron open' : 'chevron'} />
      <span className="candidate-insight">{item.insight}</span>
      {item.tags.length > 0 && <span className="candidate-tags">{item.tags.slice(0, 4).map((tag) => <span key={tag} className="tag">{tag}</span>)}</span>}
    </button>
    {expanded && <div className="candidate-body">
      {item.effect && <p className="insight-effect">{item.effect}</p>}
      {(item.verify_plan?.opponents || item.verify_plan?.observe || item.verify_plan?.pass_criteria) && <div className="verify-plan">
        {item.verify_plan.opponents && <span><b>对手</b>{item.verify_plan.opponents}</span>}
        {item.verify_plan.observe && <span><b>观察</b>{item.verify_plan.observe}</span>}
        {item.verify_plan.pass_criteria && <span><b>通过标准</b>{item.verify_plan.pass_criteria}</span>}
      </div>}
      {item.code && <details className="insight-code"><summary>查看代码片段</summary><pre tabIndex={0}>{item.code}</pre></details>}
    </div>}
    <div className="candidate-actions">
      {decision === 'saved' && <span className="candidate-badge saved"><Check size={13} />已入库</span>}
      {decision === 'skipped' && <span className="candidate-badge skipped"><X size={13} />已舍弃</span>}
      {!decision && <>
        <button type="button" className="button" disabled={saving} onClick={onSave}><Plus size={14} />{saving ? '入库中…' : '入库'}</button>
        <button type="button" className="button quiet" disabled={saving} onClick={onSkip}>舍弃</button>
      </>}
    </div>
  </article>;
}

export function VersionComparison({ onInsightSaved }: { onInsightSaved?: () => void }) {
  const [status, setStatus] = useState<ModelStatus>();
  const [baseline, setBaseline] = useState<File[]>([]);
  const [candidate, setCandidate] = useState<File[]>([]);
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);

  const [candidates, setCandidates] = useState<InsightCandidate[]>([]);
  const [decisions, setDecisions] = useState<Record<number, Decision>>({});
  const [extracting, setExtracting] = useState(false);
  const [saving, setSaving] = useState<number | null>(null);

  function refreshStatus() {
    api<ModelStatus>('/api/version-comparison/status').then(setStatus).catch(() => setStatus(undefined));
  }

  useEffect(refreshStatus, []);

  function resetOutput() {
    setReport(undefined);
    setCandidates([]);
    setDecisions({});
    setError('');
  }

  const baselineTotal = baseline.reduce((sum, file) => sum + file.size, 0);
  const candidateTotal = candidate.reduce((sum, file) => sum + file.size, 0);
  const ready = baseline.length > 0 && candidate.length > 0 &&
    baselineTotal <= MAX_TOTAL && candidateTotal <= MAX_TOTAL;

  async function generate() {
    if (!ready) return;
    setPending(true);
    setError('');
    setReport(undefined);
    try {
      const body = new FormData();
      baseline.forEach((file) => body.append('baseline', file));
      candidate.forEach((file) => body.append('candidate', file));
      setReport(await api<Report>('/api/version-comparison/generate', { method: 'POST', body }));
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setPending(false);
      refreshStatus();
    }
  }

  async function extract() {
    if (!ready) return;
    setExtracting(true);
    setError('');
    setCandidates([]);
    setDecisions({});
    try {
      const body = new FormData();
      baseline.forEach((file) => body.append('baseline', file));
      candidate.forEach((file) => body.append('candidate', file));
      const result = await api<{ candidates: InsightCandidate[] }>('/api/version-comparison/extract-insights', { method: 'POST', body });
      setCandidates(result.candidates);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setExtracting(false);
      refreshStatus();
    }
  }

  async function saveCandidate(index: number) {
    const item = candidates[index];
    if (!item || decisions[index]) return;
    setSaving(index);
    try {
      await api('/api/insights', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ insight: item.insight, code: item.code, tags: item.tags, source: '策略对照提炼', effect: item.effect, verify_plan: item.verify_plan ?? {} }),
      });
      setDecisions((current) => ({ ...current, [index]: 'saved' }));
      onInsightSaved?.();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(null);
    }
  }

  function skipCandidate(index: number) {
    if (decisions[index]) return;
    setDecisions((current) => ({ ...current, [index]: 'skipped' }));
  }

  function archiveCandidates() {
    setCandidates([]);
    setDecisions({});
    setError('');
  }

  const pendingCandidates = candidates.map((item, index) => ({ item, index })).filter(({ index }) => !decisions[index]);
  const processedCandidates = candidates.map((item, index) => ({ item, index })).filter(({ index }) => decisions[index]);

  return <section className="panel version-comparison">
    <header className="panel-head"><h2><GitCompareArrows size={18} />策略源码对照</h2></header>
    <div className="form">
      <div className="version-slots">
        <SourceSlot title="基准策略源码" files={baseline} disabled={pending || extracting} onSelect={(files) => { setBaseline(files); resetOutput(); }} />
        <SourceSlot title="对照策略源码" files={candidate} disabled={pending || extracting} onSelect={(files) => { setCandidate(files); resetOutput(); }} />
      </div>
      <div className="version-actions">
        <button className="button primary" disabled={!ready || pending || extracting} onClick={generate}>
          <Sparkles size={15} />用 DeepSeek 分析源码
        </button>
        <button className="button" disabled={!ready || pending || extracting} onClick={extract}>
          <Lightbulb size={15} />{extracting ? '提炼中…' : '提炼双方优点'}
        </button>
        <span className="form-hint">{status?.configured ? `${status.model} 已配置密钥` : status ? 'DeepSeek 未配置密钥' : 'DeepSeek 配置状态未读取'}</span>
      </div>
      {ready && <p className="form-hint">将把所选源码文件的内容发送给 DeepSeek 进行分析对比，密钥与本地文件都不会上传到别处。</p>}
      {pending && <p className="form-hint" role="status">正在分析源码…</p>}
      {error && <p className="error" role="alert">{error}</p>}
    </div>
    {report && <section className="version-report" aria-label="DeepSeek 源码分析报告">
      <h3>DeepSeek 源码分析报告</h3>
      <h4>整体变化</h4><p>{report.resultChange}</p>
      {report.changes.length > 0 && <><h4>代码差异</h4><ul>{report.changes.map((item, index) => <li key={index}>{item}</li>)}</ul></>}
      <h4>归因证据</h4><ul>{report.attributionEvidence.map((item, index) => <li key={index}>{item}</li>)}</ul>
    </section>}
    {candidates.length > 0 && <section className="insight-candidates" aria-label="进化候选">
      <header className="candidates-head">
        <h3><Lightbulb size={15} />进化候选</h3>
        <span className="count">{pendingCandidates.length ? `待处理 ${pendingCandidates.length} / ${candidates.length}` : '已全部处理'}</span>
        <button type="button" className="button quiet" onClick={archiveCandidates}><Archive size={14} />归档清空</button>
      </header>
      {pendingCandidates.map(({ item, index }) =>
        <CandidateCard key={index} item={item} saving={saving === index}
          onSave={() => saveCandidate(index)} onSkip={() => skipCandidate(index)} />)}
      {pendingCandidates.length === 0 && <p className="form-hint">本批候选已全部取舍完毕，可点「归档清空」开始下一轮提炼。</p>}
      {processedCandidates.length > 0 && <div className="candidates-processed">
        <p className="candidates-done-label">已处理 {processedCandidates.length} 条</p>
        {processedCandidates.map(({ item, index }) =>
          <CandidateCard key={index} item={item} decision={decisions[index]} saving={false}
            onSave={() => {}} onSkip={() => {}} />)}
      </div>}
    </section>}
  </section>;
}
