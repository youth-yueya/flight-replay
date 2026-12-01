import { useEffect, useMemo, useRef, useState } from 'react';
import { LocateFixed, Minus, Plus } from 'lucide-react';
import { pointAt, sideColors, type Point, type Track } from './replay';

type Props = {
  tracks: Track[];
  time: number;
  focused: string | null;
  trails: boolean;
  targetLinks: boolean;
};

function colorFor(track: Track) {
  if (track.coalition === 'Enemies') return sideColors.Enemies;
  if (track.coalition === 'Allies') return sideColors.Allies;
  if (track.kind === 'reference') return '#e4b75b';
  return '#c4ccd5';
}

export function TrackCanvas({ tracks, time, focused, trails, targetLinks }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [zoom, setZoom] = useState(1);

  const bounds = useMemo(() => {
    const positions = tracks
      .filter((track) => track.kind === 'aircraft' || track.kind === 'missile')
      .flatMap((track) => track.points.map((point) => point));
    const visible = positions.length ? positions : tracks.flatMap((track) => track.points);
    let west = Infinity, east = -Infinity, south = Infinity, north = -Infinity;
    for (const point of visible) {
      west = Math.min(west, point.lon);
      east = Math.max(east, point.lon);
      south = Math.min(south, point.lat);
      north = Math.max(north, point.lat);
    }
    const lonSpan = Math.max(0.015, east - west);
    const latSpan = Math.max(0.015, north - south);
    const padLon = lonSpan * 0.08;
    const padLat = latSpan * 0.1;
    return { west: west - padLon, east: east + padLon, south: south - padLat, north: north + padLat };
  }, [tracks]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const observer = new ResizeObserver(([entry]) => {
      setSize({ width: entry.contentRect.width, height: entry.contentRect.height });
    });
    observer.observe(canvas);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const canvas = canvasRef.current;
    const { width, height } = size;
    if (!canvas || !width || !height) return;
    const ratio = window.devicePixelRatio || 1;
    const pixelWidth = Math.round(width * ratio);
    const pixelHeight = Math.round(height * ratio);
    if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
      canvas.width = pixelWidth;
      canvas.height = pixelHeight;
    }
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const centerLon = (bounds.west + bounds.east) / 2;
    const centerLat = (bounds.south + bounds.north) / 2;
    const correction = Math.max(0.1, Math.cos(centerLat * Math.PI / 180));
    const scale = zoom * Math.min(
      width * 0.88 / ((bounds.east - bounds.west) * correction),
      height * 0.83 / (bounds.north - bounds.south),
    );
    const xy = (point: Point) => [
      width / 2 + (point.lon - centerLon) * correction * scale,
      height / 2 - (point.lat - centerLat) * scale,
    ] as const;

    ctx.strokeStyle = '#263544';
    ctx.lineWidth = 1;
    ctx.setLineDash([]);
    ctx.font = '10px Consolas, monospace';
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'center';
    for (let step = 0; step <= 4; step += 1) {
      const x = width * (step + 1) / 6;
      const longitude = bounds.west + (bounds.east - bounds.west) * step / 4;
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, height);
      ctx.stroke();
      ctx.fillStyle = '#748697';
      ctx.fillText(longitude.toFixed(3) + '°', x, height - 13);

      const y = height * (step + 1) / 6;
      const latitude = bounds.north - (bounds.north - bounds.south) * step / 4;
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(width, y);
      ctx.stroke();
      ctx.textAlign = 'left';
      ctx.fillText(latitude.toFixed(3) + '°', 9, y - 9);
      ctx.textAlign = 'center';
    }

    const current = new Map<string, Point>();
    for (const track of tracks) {
      if (track.kind === 'reference') continue;
      const point = pointAt(track, time);
      if (point) current.set(track.name, point);
    }

    if (targetLinks) {
      for (const track of tracks.filter((item) => item.kind === 'missile')) {
        const missile = pointAt(track, time);
        const target = track.target ? current.get(track.target) : undefined;
        if (!missile || !target) continue;
        const [x1, y1] = xy(missile);
        const [x2, y2] = xy(target);
        ctx.globalAlpha = focused && focused !== track.id ? 0.18 : 0.62;
        ctx.strokeStyle = colorFor(track);
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 5]);
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
      }
    }

    for (const track of tracks) {
      if (track.kind === 'reference') {
        const point = track.points[0];
        const [x, y] = xy(point);
        ctx.globalAlpha = 0.65;
        ctx.strokeStyle = colorFor(track);
        ctx.lineWidth = 1;
        ctx.setLineDash([]);
        ctx.beginPath();
        ctx.arc(x, y, 5, 0, Math.PI * 2);
        ctx.moveTo(x - 9, y);
        ctx.lineTo(x + 9, y);
        ctx.moveTo(x, y - 9);
        ctx.lineTo(x, y + 9);
        ctx.stroke();
        if (track.name.includes('CENTER')) {
          ctx.fillStyle = colorFor(track);
          ctx.font = '10px system-ui, sans-serif';
          ctx.textAlign = 'left';
          ctx.fillText(track.name, x + 11, y - 8);
        }
        continue;
      }
      const tint = colorFor(track);
      const isFocused = !focused || track.id === focused;
      const alpha = isFocused ? 1 : 0.22;
      ctx.globalAlpha = alpha;
      ctx.strokeStyle = tint;
      ctx.setLineDash([5, 6]);
      ctx.lineWidth = track.kind === 'missile' ? 1.1 : 1.3;
      if (trails && track.points.length > 1) {
        ctx.beginPath();
        let started = false;
        for (const point of track.points) {
          if (point.time > time) break;
          const [x, y] = xy(point);
          if (started) ctx.lineTo(x, y);
          else { ctx.moveTo(x, y); started = true; }
        }
        ctx.stroke();
      }
      const point = pointAt(track, time);
      if (!point) continue;
      const [x, y] = xy(point);
      ctx.setLineDash([]);
      ctx.fillStyle = tint;
      ctx.strokeStyle = tint;
      if (track.kind === 'aircraft') {
        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(((point.heading ?? 0) - 90) * Math.PI / 180);
        ctx.beginPath();
        ctx.moveTo(11, 0);
        ctx.lineTo(-7, -6);
        ctx.lineTo(-4, 0);
        ctx.lineTo(-7, 6);
        ctx.closePath();
        ctx.fill();
        ctx.restore();
        ctx.beginPath();
        ctx.arc(x, y, 15, 0, Math.PI * 2);
        ctx.strokeStyle = tint;
        ctx.lineWidth = focused === track.id ? 1.7 : 0.8;
        ctx.stroke();
      } else if (track.kind === 'missile') {
        ctx.beginPath();
        ctx.moveTo(x, y - 4);
        ctx.lineTo(x + 4, y);
        ctx.lineTo(x, y + 4);
        ctx.lineTo(x - 4, y);
        ctx.closePath();
        ctx.fill();
      }
      const label = track.name.length > 18 ? track.name.slice(0, 18) + '…' : track.name;
      ctx.font = track.kind === 'aircraft' ? '600 11px system-ui, sans-serif' : '10px Consolas, monospace';
      ctx.textAlign = 'left';
      const labelX = x + 15;
      const labelY = y - 10;
      const labelWidth = ctx.measureText(label).width;
      ctx.fillStyle = '#131c24';
      ctx.fillRect(labelX - 4, labelY - 8, labelWidth + 9, 17);
      ctx.fillStyle = tint;
      ctx.fillText(label, labelX, labelY);
    }
    ctx.globalAlpha = 1;
  }, [size, bounds, tracks, time, focused, zoom, trails, targetLinks]);

  return <div className="map">
    <canvas ref={canvasRef} aria-label="红蓝双方飞机与导弹轨迹" role="img" />
    <div className="map-legend"><span><i className="red-dot" />红方</span><span><i className="blue-dot" />蓝方</span><span><i className="missile-dot" />导弹</span></div>
    <div className="map-tools">
      <button className="icon-button" title="放大" aria-label="放大" disabled={zoom >= 4} onClick={() => setZoom((value) => Math.min(4, value * 1.25))}><Plus size={17} /></button>
      <button className="icon-button" title="缩小" aria-label="缩小" disabled={zoom <= 0.5} onClick={() => setZoom((value) => Math.max(0.5, value / 1.25))}><Minus size={17} /></button>
      <button className="icon-button" title="重置缩放" aria-label="重置缩放" onClick={() => setZoom(1)}><LocateFixed size={17} /></button>
    </div>
  </div>;
}
