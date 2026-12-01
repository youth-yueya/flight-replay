import { useEffect, useMemo, useState } from 'react';
import { ArrowRight, Volume2, VolumeX } from 'lucide-react';
import { clock, sideName, type FlightEvent, type Replay } from './replay';

type CommentaryEntry = { time: number; text: string };

function callsignLabel(callsign: string) {
  const lower = callsign.toLowerCase();
  const num = callsign.match(/(\d+)\s*$/)?.[1];
  const side = lower.startsWith('red') ? '红方' : lower.startsWith('blue') ? '蓝方' : '';
  return side && num ? `${side}${num}号机` : callsign;
}

function describeEvent(event: FlightEvent): string {
  const detail = event.detail ?? '';
  // 用事件时刻做确定性哈希，让解说词在多次播放间保持一致，又带变化、不重复。
  const seed = Math.abs(Math.floor(event.time * 10) + (event.trackId?.length ?? 0));
  const pick = <T,>(items: T[]) => items[seed % items.length];

  if (event.kind === 'launch') {
    const [attacker, rest] = detail.split(' → ');
    const [target, weapon] = (rest ?? '').split(' · ');
    const shooter = callsignLabel(attacker?.trim() ?? '');
    const aim = callsignLabel(target?.trim() ?? '');
    const missile = weapon?.trim() || '导弹';
    return pick([
      `${shooter}果断开火！一枚 ${missile} 呼啸而出，直扑${aim}！`,
      `锁定完成！${shooter}发射 ${missile}，${aim} 危在旦夕！`,
      `${shooter}率先发难，${missile} 拖着尾焰直取${aim}！`,
      `漂亮的一击！${shooter}的 ${missile} 已经出膛，直奔${aim}！`,
      `${shooter}出手了！${missile} 破空而去，死死咬住${aim}！`,
    ]);
  }
  if (event.kind === 'missile_end') {
    const [target, distText] = detail.split(' · ');
    const match = /([\d,]+)\s*m/.exec(distText ?? '');
    const distance = match ? `${(parseFloat(match[1].replace(/,/g, '')) / 1000).toFixed(1)} 公里` : '';
    const aim = callsignLabel(target?.trim() ?? '');
    return pick([
      `导弹擦肩而过！${aim}${distance ? `在 ${distance} 外` : ''}惊险躲过一劫！`,
      `好险！射向${aim}的导弹${distance ? `在 ${distance} 处` : ''}失去目标，死里逃生！`,
      `${aim}极限规避成功，导弹${distance ? `在 ${distance} 处` : ''}功亏一篑！`,
      `这一发落空了！${aim}${distance ? `在 ${distance} 处` : ''}闪开了致命一击！`,
    ]);
  }
  if (event.kind === 'maneuver') {
    const callsign = (detail.split(' · ')[0] ?? '').trim();
    const who = callsignLabel(callsign);
    return pick([
      `${who}立刻转入「${event.title}」，抢占有利态势！`,
      `漂亮！${who}一个「${event.title}」，摆脱了危险！`,
      `${who}当机立断，祭出「${event.title}」！`,
      `${who}的「${event.title}」来得很及时，局势有变！`,
    ]);
  }
  if (event.kind === 'track_end') {
    const callsign = (detail.split(' · ')[0] ?? '').trim() || event.trackId || '';
    const who = callsignLabel(callsign);
    return pick([
      `${who}退出战斗！战局风云突变！`,
      `${who}被击落，战场瞬间失衡！`,
      `${who}的航迹消失了，战斗进入白热化！`,
      `${who}倒下了！胜负的天平开始倾斜！`,
    ]);
  }
  return `${event.title}${detail ? `：${detail}` : ''}`;
}

function buildTimeline(events: FlightEvent[]): CommentaryEntry[] {
  const bySecond = new Map<number, { time: number; texts: string[] }>();
  for (const event of events) {
    const second = Math.floor(event.time);
    const group = bySecond.get(second) ?? { time: event.time, texts: [] };
    group.time = Math.min(event.time, group.time);
    group.texts.push(describeEvent(event));
    bySecond.set(second, group);
  }
  return Array.from(bySecond.values(), ({ time, texts }) => ({ time, text: texts.join(' ') }))
    .sort((a, b) => a.time - b.time);
}

function useLocalVoice() {
  const [voice, setVoice] = useState<SpeechSynthesisVoice>();
  useEffect(() => {
    const synth = window.speechSynthesis;
    if (!synth || !window.SpeechSynthesisUtterance) return;
    const refresh = () => {
      const voices = synth.getVoices().filter((item) => item.localService);
      setVoice(voices.find((item) => /^zh[-_]cn$/i.test(item.lang)) ??
        voices.find((item) => /^zh\b/i.test(item.lang)));
    };
    refresh();
    synth.addEventListener('voiceschanged', refresh);
    return () => synth.removeEventListener('voiceschanged', refresh);
  }, []);
  return voice;
}

export function ReplayCommentary({ replay, time, playing, seek }: {
  replay: Replay;
  time: number;
  playing: boolean;
  seek: (time: number) => void;
}) {
  const timeline = useMemo(() => buildTimeline(replay.events), [replay.events]);
  const nextIndex = timeline.findIndex((entry) => entry.time > time);
  const active = timeline[(nextIndex < 0 ? timeline.length : nextIndex) - 1];
  const [enabled, setEnabled] = useState(false);
  const [voiceError, setVoiceError] = useState(false);
  const voice = useLocalVoice();
  const officialResult = replay.verifiedMatchResult;
  const side = officialResult?.mySide ?? replay.mySide;

  useEffect(() => {
    if (!enabled || !voice || !playing || !active) return;
    const synth = window.speechSynthesis;
    const utterance = new SpeechSynthesisUtterance(active.text);
    utterance.voice = voice;
    utterance.lang = voice.lang;
    utterance.onerror = (event) => {
      if (event.error === 'interrupted' || event.error === 'canceled') return;
      setVoiceError(true);
      setEnabled(false);
    };
    synth.speak(utterance);
    return () => {
      utterance.onerror = null;
      synth.cancel();
    };
  }, [active, enabled, playing, voice]);

  const score = officialResult && (officialResult.blueScore - officialResult.redScore) *
    (officialResult.mySide === 'Allies' ? 1 : -1);
  const outcome = score === 0 ? '平局' : (score ?? 0) > 0 ? '胜' : '负';

  return <section className="commentary-workbench" aria-label="解说工作台">
    <header className="commentary-heading">
      <div><h3>对局摘要</h3><p>{officialResult ? `官网对局 #${officialResult.matchId}` : '本地回放'}</p></div>
      <button type="button" className="icon-button" aria-label="语音播报" aria-pressed={enabled} disabled={!voice}
        title={voice ? '语音播报' : '未检测到本机中文语音'} onClick={() => {
          setVoiceError(false);
          setEnabled(!enabled);
        }}>{enabled ? <Volume2 size={16} /> : <VolumeX size={16} />}</button>
    </header>
    <dl className="commentary-facts">
      {officialResult && <><div><dt>我方模型</dt><dd>{officialResult.model}</dd></div><div><dt>对手</dt><dd>{officialResult.opponent}</dd></div></>}
      <div><dt>{officialResult ? '官网我方阵营' : '我方阵营'}</dt><dd data-side={side ?? undefined}>{side ? sideName(side) : '待确认'}</dd></div>
      <div><dt>回放时长</dt><dd>{clock(replay.duration)}</dd></div>
      {officialResult ? <>
        <div><dt>比分（红 / 蓝）</dt><dd>{officialResult.redScore} : {officialResult.blueScore}</dd></div>
        <div><dt>我方结果</dt><dd>{outcome}</dd></div>
        <div><dt>我方 Elo 变化</dt><dd>{officialResult.eloDelta > 0 ? '+' : ''}{officialResult.eloDelta}</dd></div>
      </> : <div><dt>官网结果</dt><dd>未关联</dd></div>}
    </dl>
    {voiceError && <p className="error commentary-voice-error" role="status">语音播报未能启动。</p>}
    <div className="commentary-current">
      <h3>当前解说</h3>
      <p>{active?.text ?? (timeline.length ? '尚未到达首条记录。' : '这份回放没有可解说的事件。')}</p>
    </div>
    {timeline.length > 0 && <>
      <div className="commentary-timeline-heading"><h3>解说时间轴</h3><span>{timeline.length} 条 · ACMI</span></div>
      <ol className="commentary-timeline">
        {timeline.map((entry) => <li key={entry.time}>
          <button type="button" aria-current={entry === active ? 'time' : undefined} onClick={() => seek(entry.time)}>
            <time>{clock(entry.time)}</time><span>{entry.text}</span><ArrowRight size={14} aria-hidden="true" />
          </button>
        </li>)}
      </ol>
    </>}
  </section>;
}
