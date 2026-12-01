export type Coalition = 'Allies' | 'Enemies' | null;
export type EntityKind = 'aircraft' | 'missile' | 'reference' | 'other';

export type Point = {
  time: number;
  lon: number;
  lat: number;
  altitude: number;
  roll: number | null;
  pitch: number | null;
  heading: number | null;
  speed: number | null;
  missileCount: number | null;
  maneuverType: string | null;
  maneuverPhase: string | null;
  target: string | null;
  launcher: string | null;
  launchType: string | null;
  missileDistance: number | null;
  timeSinceCreation: number | null;
};

export type Track = {
  id: string;
  name: string;
  platform: string;
  typeName: string;
  kind: EntityKind;
  coalition: Coalition;
  color: string | null;
  launcher: string | null;
  target: string | null;
  launchType: string | null;
  startTime: number;
  endTime: number;
  points: Point[];
};

export type FlightEvent = {
  time: number;
  kind: 'launch' | 'missile_end' | 'maneuver' | 'track_end' | 'event';
  trackId: string | null;
  title: string;
  detail: string;
};

export type Summary = {
  id: string;
  name: string;
  version: string;
  source: 'demo' | 'import';
  notes: string;
};

export type VerifiedMatchResult = {
  matchId: number;
  model: string;
  opponent: string;
  mySide: NonNullable<Coalition>;
  redScore: number;
  blueScore: number;
  eloDelta: number;
};

export type Replay = Summary & {
  mySide: Coalition;
  verifiedMatchResult?: VerifiedMatchResult | null;
  schemaVersion: number;
  title: string;
  referenceTime: string | null;
  tracks: Track[];
  events: FlightEvent[];
  duration: number;
  sampleCount: number;
  aircraftCount: number;
  missileCount: number;
  trackedAtEnd: number;
  earlyTrackEnds: number;
  maneuverCount: number;
  firstLaunchTime: number | null;
};

export const sideColors = {
  Enemies: '#ff727c',
  Allies: '#60aaff',
} as const;

export const sideNames: Record<Exclude<Coalition, null>, string> = {
  Enemies: '红方',
  Allies: '蓝方',
};

export const maneuverNames: Record<string, string> = {
  NONE: '待机',
  CLIMB_POSITION: '爬升占位',
  FAST_APPROACH: '高速接敌',
  OFFSET_APPROACH: '偏置接敌',
  DIRECT_APPROACH: '直接接敌',
  CRANK_SUPPORT: 'Crank 支援',
  BEAM_DEFEND: 'Beam 防御',
  EXTEND: '延伸脱离',
  DESCEND_ACCELERATE: '加速下降',
  ZONE_RESET: '区域重置',
};

export function sideName(coalition: Coalition) {
  return coalition ? sideNames[coalition] : '未分组';
}

export function clock(time: number) {
  const seconds = Math.max(0, Math.floor(time));
  const minutes = Math.floor(seconds / 60);
  return [minutes, seconds % 60].map((value) => String(value).padStart(2, '0')).join(':');
}

export function api<T>(url: string, options?: RequestInit): Promise<T> {
  return fetch(url, options).then(async (response) => {
    if (!response.ok) {
      const body = await response.json().catch(() => null);
      throw new Error(typeof body?.detail === 'string' ? body.detail : `请求失败（${response.status}）`);
    }
    return response.json();
  });
}

function interpolateAngle(start: number | null, end: number | null, ratio: number) {
  if (start === null || end === null) return end ?? start;
  const difference = ((end - start + 540) % 360) - 180;
  return (start + difference * ratio + 360) % 360;
}

export function pointAt(track: Track, time: number): Point | undefined {
  const points = track.points;
  if (time < points[0].time || time > points[points.length - 1].time) return undefined;
  let low = 0;
  let high = points.length - 1;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if (points[middle].time < time) low = middle + 1;
    else high = middle;
  }
  const next = points[low];
  if (next.time === time || low === 0) return next;
  const previous = points[low - 1];
  const span = next.time - previous.time;
  const ratio = span > 0 ? (time - previous.time) / span : 0;
  const blend = (a: number | null, b: number | null) => a === null || b === null ? b ?? a : a + ratio * (b - a);
  return {
    ...next,
    time,
    lon: blend(previous.lon, next.lon) ?? next.lon,
    lat: blend(previous.lat, next.lat) ?? next.lat,
    altitude: blend(previous.altitude, next.altitude) ?? next.altitude,
    heading: interpolateAngle(previous.heading, next.heading, ratio),
    speed: blend(previous.speed, next.speed),
    missileCount: next.missileCount ?? previous.missileCount,
  };
}
