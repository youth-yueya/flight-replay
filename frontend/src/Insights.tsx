import { useEffect, useState, type FormEvent } from 'react';
import { BookOpenCheck, ChevronRight, Pencil, Plus, Sparkles, Tag, Trash2, X } from 'lucide-react';
import { api } from './replay';

type Insight = {
  id: string;
  insight: string;
  code: string;
  tags: string[];
  source: string;
  effect: string;
  created_at: string;
  verified: string | null;
  verify_note: string;
  verify_plan: { opponents?: string; observe?: string; pass_criteria?: string };
};

const verifiedLabel: Record<string, string> = {
  win: '胜 · 加权优先采纳',
  lose: '负 · 降权',
  draw: '平 · 中性',
};

function createdLabel(iso: string) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
}

function InsightCard({ item, onRemove, onEdit }: { item: Insight; onRemove: () => void; onEdit: () => void }) {
  const [expanded, setExpanded] = useState(false);
  const hasPlan = Boolean(item.verify_plan?.opponents || item.verify_plan?.observe || item.verify_plan?.pass_criteria);
  return <article className={expanded ? 'insight-card open' : 'insight-card'}>
    <button type="button" className="insight-row" onClick={() => setExpanded(!expanded)} aria-expanded={expanded}>
      <ChevronRight size={14} className={expanded ? 'chevron open' : 'chevron'} />
      <span className="insight-row-text">{item.insight}</span>
      {item.verified ? <span className={`insight-verify ${item.verified}`}>{verifiedLabel[item.verified]}</span> : <span className="insight-verify none">未验证 · 排最后</span>}
    </button>
    {expanded && <div className="insight-body">
      {item.tags.length > 0 && <div className="insight-tags">{item.tags.map((tag) => <span key={tag} className="tag"><Tag size={12} />{tag}</span>)}</div>}
      {item.effect && <p className="insight-effect">{item.effect}</p>}
      {hasPlan && <div className="verify-plan">
        {item.verify_plan.opponents && <span><b>对手</b>{item.verify_plan.opponents}</span>}
        {item.verify_plan.observe && <span><b>观察</b>{item.verify_plan.observe}</span>}
        {item.verify_plan.pass_criteria && <span><b>通过标准</b>{item.verify_plan.pass_criteria}</span>}
      </div>}
      {item.code && <details className="insight-code"><summary>查看代码片段</summary><pre tabIndex={0}>{item.code}</pre></details>}
      <footer className="insight-meta">
        {item.source && <span>来源：{item.source}</span>}
        <span>入库于 {createdLabel(item.created_at)}</span>
        {item.verify_note && <span>{item.verify_note}</span>}
      </footer>
      <div className="insight-row-actions">
        <button type="button" className="button" onClick={onEdit}><Pencil size={14} />编辑</button>
        <button type="button" className="button quiet" onClick={onRemove}><Trash2 size={14} />删除</button>
      </div>
    </div>}
  </article>;
}

export function Insights({ refreshToken }: { refreshToken?: number }) {
  const [insights, setInsights] = useState<Insight[]>([]);
  const [error, setError] = useState('');
  const [loaded, setLoaded] = useState(false);

  const [showForm, setShowForm] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [insight, setInsight] = useState('');
  const [code, setCode] = useState('');
  const [tags, setTags] = useState('');
  const [source, setSource] = useState('');
  const [effect, setEffect] = useState('');
  const [verifyPlan, setVerifyPlan] = useState<{ opponents?: string; observe?: string; pass_criteria?: string }>({});
  const [pending, setPending] = useState(false);
  const [formError, setFormError] = useState('');

  function load() {
    api<Insight[]>('/api/insights')
      .then((records) => { setInsights(records); setLoaded(true); })
      .catch((reason) => { setError(reason.message); setLoaded(true); });
  }

  useEffect(load, [refreshToken]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!insight.trim()) return;
    setPending(true);
    setFormError('');
    const payload = {
      insight: insight.trim(),
      code,
      tags: tags.split(/[,，]/).map((tag) => tag.trim()).filter(Boolean),
      source: source.trim(),
      effect,
      verify_plan: verifyPlan,
    };
    try {
      if (editingId) {
        await api(`/api/insights/${editingId}`, {
          method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
        });
      } else {
        await api('/api/insights', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
        });
      }
      resetForm();
      load();
    } catch (reason) {
      setFormError((reason as Error).message);
    } finally {
      setPending(false);
    }
  }

  function resetForm() {
    setInsight('');
    setCode('');
    setTags('');
    setSource('');
    setEffect('');
    setVerifyPlan({});
    setEditingId(null);
    setShowForm(false);
    setFormError('');
  }

  function edit(item: Insight) {
    setEditingId(item.id);
    setInsight(item.insight);
    setCode(item.code);
    setTags(item.tags.join(', '));
    setSource(item.source);
    setEffect(item.effect);
    setVerifyPlan(item.verify_plan ?? {});
    setShowForm(true);
  }

  async function remove(id: string) {
    try {
      await api(`/api/insights/${id}`, { method: 'DELETE' });
      setInsights((current) => current.filter((item) => item.id !== id));
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  return <section className="panel insights">
    <header className="panel-head">
      <h2><BookOpenCheck size={18} />进化库</h2>
      <div className="insights-head-actions">
        <span className="count">{insights.length} 条洞察</span>
        <button type="button" className={showForm ? 'button primary' : 'button'} onClick={() => { if (showForm) resetForm(); else setShowForm(true); }}>
          <Plus size={15} />{showForm ? '收起表单' : '手动添加'}
        </button>
      </div>
    </header>

    {showForm && <form className="insight-form" onSubmit={submit}>
      <label>洞察内容<textarea maxLength={2000} required value={insight} placeholder="一句话说清这个可复用的战术/决策优点…" onChange={(event) => setInsight(event.target.value)} /></label>
      <label>代码片段<textarea maxLength={20000} value={code} placeholder="对应的代码片段（选填）" onChange={(event) => setCode(event.target.value)} /></label>
      <div className="insight-form-row">
        <label>标签<input maxLength={120} value={tags} placeholder="接敌机动, 目标分配（逗号分隔）" onChange={(event) => setTags(event.target.value)} /></label>
        <label>来源<input maxLength={200} value={source} placeholder="例如 SkateGuard_v2 vs v3" onChange={(event) => setSource(event.target.value)} /></label>
      </div>
      <label>预期效果<textarea maxLength={2000} value={effect} placeholder="为什么有效、预期带来什么收益…" onChange={(event) => setEffect(event.target.value)} /></label>
      <div className="insight-form-row">
        <label>验证对手<input maxLength={200} value={verifyPlan.opponents ?? ''} placeholder="用什么对手/陪练测（选填）" onChange={(event) => setVerifyPlan({ ...verifyPlan, opponents: event.target.value })} /></label>
        <label>观察指标<input maxLength={200} value={verifyPlan.observe ?? ''} placeholder="看什么指标（选填）" onChange={(event) => setVerifyPlan({ ...verifyPlan, observe: event.target.value })} /></label>
      </div>
      <label>通过标准<input maxLength={200} value={verifyPlan.pass_criteria ?? ''} placeholder="什么算通过，如胜率提升或不降（选填）" onChange={(event) => setVerifyPlan({ ...verifyPlan, pass_criteria: event.target.value })} /></label>
      <div className="insight-form-actions">
        <span role="status">{formError || (pending ? (editingId ? '正在保存…' : '正在入库…') : '')}</span>
        {editingId && <button type="button" className="button" onClick={resetForm}><X size={14} />取消</button>}
        <button className="button primary" disabled={pending || !insight.trim()}>{editingId ? '保存修改' : '保存到进化库'}</button>
      </div>
    </form>}

    {error && <p className="error" role="alert">{error}</p>}
    {!loaded && !error && <p className="status">正在读取进化库…</p>}
    {loaded && !error && insights.length === 0 && <p className="status">进化库还是空的。可手动添加，或在「策略对照」里用大模型提炼双方优点后确认入库。</p>}

    <div className="insight-list">
      {insights.map((item) => <InsightCard key={item.id} item={item} onRemove={() => remove(item.id)} onEdit={() => edit(item)} />)}
    </div>
  </section>;
}
