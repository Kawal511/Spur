import type { Case, Payment, Pattern, View } from "../api/client";
import { at, hoursBetween, moment, usd } from "../lib/format";

const INK = "#16181B", RED = "#CF3B14", GREY = "#7C8187", RAIL = "#C5C7C1", QUIET = "#5F6469";
const flagColor = (flagged: boolean) => (flagged ? RED : GREY);

const FAN_IN = [4, 16, 28, 40, 52].map((y) => <path key={y} d={`M2 ${y}C48 ${y} 40 28 94 28`} />);
const FAN_OUT = [4, 16, 28, 40, 52].map((y) => <path key={y} d={`M2 28C56 28 48 ${y} 94 ${y}`} />);
const GLYPHS: Record<Pattern, React.ReactNode> = {
  passed: <><path d="M2 28H34M62 28H94" /><path d="M34 28H62" strokeWidth="14" /></>,
  collected: FAN_IN,
  spread: FAN_OUT,
  back: <><path d="M61 9A23 23 0 1 1 36 9" /><path d="M54 2l8 7-9 5" /></>,
  split: [4, 20, 36, 52].map((y) => <path key={y} d={`M2 28C26 28 24 ${y} 48 ${y}C72 ${y} 70 28 94 28`} />),
  none: <path d="M2 28H94" />,
};
export function Glyph({ pattern, width = 48 }: { pattern: Pattern; width?: number }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 96 56" width={width} height={(width * 56) / 96} fill="none" stroke={INK} strokeWidth={width < 60 ? 4 : 3}>
      {GLYPHS[pattern]}
    </svg>
  );
}

const cut = (text: string, length: number) => (text.length > length ? `${text.slice(0, length - 1)}…` : text);

/** The small chart in a case box. It uses only the stored facts of the case. */
export function CaseChart({ found }: { found: Case }) {
  if (found.pattern === "passed" && found.hours !== null) return <HeldSmall hours={found.hours} />;
  const lines = Math.min(found.size ?? 0, 9);
  if ((found.pattern === "collected" || found.pattern === "spread" || found.pattern === "split") && lines > 0) {
    const ys = Array.from({ length: lines }, (_, i) => 63 + (i - (lines - 1) / 2) * Math.min(24, 100 / lines));
    return (
      <svg role="img" aria-label={found.key_fact ?? ""} viewBox="0 0 264 126" width="100%" style={{ maxWidth: 300 }} fill="none" stroke={RED} strokeWidth="3">
        {ys.map((y) => (
          <path key={y} d={found.pattern === "collected" ? `M8 ${y}C140 ${y} 120 63 250 63`
            : found.pattern === "spread" ? `M12 63C140 63 120 ${y} 254 ${y}`
              : `M8 63C70 63 70 ${y} 131 ${y}C194 ${y} 194 63 254 63`} />
        ))}
        <circle cx={found.pattern === "spread" ? 10 : 252} cy="63" r="6" fill="#fff" stroke={INK} />
      </svg>
    );
  }
  if (found.pattern === "back" && found.size) return <Ring size={found.size} label={found.key_fact ?? ""} />;
  return (
    <svg role="img" aria-label={found.key_fact ?? "One flagged payment"} viewBox="0 0 264 126" width="100%" style={{ maxWidth: 300 }}>
      <path d="M8 63H236" stroke={RED} strokeWidth="3" /><path d="M234 55l16 8-16 8z" fill={RED} />
      <circle cx="10" cy="63" r="6" fill="#fff" stroke={INK} strokeWidth="3" />
    </svg>
  );
}

function HeldSmall({ hours }: { hours: number }) {
  const x = (value: number) => 34 + (206 * Math.min(value, 72)) / 72;
  return (
    <svg role="img" aria-label={`Held the money for ${hours.toFixed(1)} hours`} viewBox="0 0 264 126" width="100%" style={{ maxWidth: 300 }}>
      {[0, 24, 48, 72].map((mark) => (
        <g key={mark}>
          <path d={`M${x(mark)} 10V104`} stroke="#DDDED9" />
          <text x={x(mark)} y="122" fontSize="13" fill={QUIET} textAnchor={mark === 0 ? "start" : mark === 72 ? "end" : "middle"}>{mark === 0 ? "In" : `${mark} h`}</text>
        </g>
      ))}
      <path d="M0 16H264M0 56H264M0 96H264" stroke={RAIL} />
      <path d={`M${x(0)} 56H${x(hours)}`} stroke={INK} strokeWidth="10" />
      <path d={`M${x(0)} 16V50M${x(hours)} 56V90`} stroke={INK} strokeWidth="2.5" />
      <path d={`M${x(0) - 5} 44h10l-5 8zM${x(hours) - 5} 86h10l-5 8z`} fill={INK} />
      <text x={hours > 54 ? x(hours) - 8 : x(hours) + 10} y="46" fontSize="14" fontWeight="600" fill={INK} textAnchor={hours > 54 ? "end" : "start"}>{hours.toFixed(1)} h</text>
    </svg>
  );
}

function Ring({ size, label }: { size: number; label: string }) {
  const spots = Array.from({ length: size }, (_, i) => {
    const angle = (2 * Math.PI * i) / size - Math.PI / 2;
    return [132 + 48 * Math.cos(angle), 63 + 48 * Math.sin(angle)] as const;
  });
  return (
    <svg role="img" aria-label={label} viewBox="0 0 264 126" width="100%" style={{ maxWidth: 300 }}>
      <circle cx="132" cy="63" r="48" fill="none" stroke={RED} strokeWidth="3" />
      {spots.map(([x, y], i) => <circle key={i} cx={x} cy={y} r="6" fill="#fff" stroke={INK} strokeWidth="3" />)}
    </svg>
  );
}

const MAX_LINES = 12;

/** Every account is a line and every payment is an arrow, so the way of the money can be followed. */
export function Trace({ payments, names }: { payments: Payment[]; names: Map<number, string> }) {
  const moved = new Map<number, number>();
  for (const p of payments) for (const side of [p.from_account_id, p.to_account_id]) moved.set(side, (moved.get(side) ?? 0) + p.about_usd);
  const kept = new Set([...moved].sort((a, b) => b[1] - a[1]).slice(0, MAX_LINES).map(([account]) => account));
  const shown = payments.filter((p) => kept.has(p.from_account_id) && kept.has(p.to_account_id));
  const first = shown[0], last = shown.at(-1);
  if (!first || !last) return <p className="dim">There are no payments between these accounts to draw.</p>;
  const seen = new Map<number, number>();
  shown.forEach((p, i) => {
    seen.set(p.from_account_id, Math.min(seen.get(p.from_account_id) ?? Infinity, 2 * i));
    seen.set(p.to_account_id, Math.max(seen.get(p.to_account_id) ?? -1, 2 * i + 1));
  });
  const senders = new Set(shown.map((p) => p.from_account_id)), receivers = new Set(shown.map((p) => p.to_account_id));
  const rank = (account: number) => (receivers.has(account) ? (senders.has(account) ? 1 : 2) : 0);
  const accounts = [...seen.keys()].sort((a, b) => rank(a) - rank(b) || seen.get(a)! - seen.get(b)!);
  const width = 820, left = 200, top = 34, gap = accounts.length > 8 ? 30 : 34;
  const start = moment(first.occurred_at).getTime(), span = Math.max(moment(last.occurred_at).getTime() - start, 3_600_000);
  const x = (time: number) => left + 14 + ((width - left - 34) * (time - start)) / span;
  const y = (account: number) => top + accounts.indexOf(account) * gap;
  const bottom = top + (accounts.length - 1) * gap;
  const days: number[] = [];
  for (let day = Math.ceil(start / 86_400_000) * 86_400_000; day <= start + span; day += 86_400_000) days.push(day);
  const label = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", timeZone: "UTC" });
  return (
    <>
      <div className="wide">
        <svg role="img" aria-label={`${shown.length} payments between ${accounts.length} accounts, from ${at(first.occurred_at)} to ${at(last.occurred_at)}. The table below has the same payments.`}
          viewBox={`0 0 ${width} ${bottom + 20}`} width="100%">
          {days.map((day) => <g key={day}><path d={`M${x(day)} 16V${bottom + 8}`} stroke="#DDDED9" />{x(day) < width - 80 && <text x={x(day) + 5} y="14" fontSize="13" fill={QUIET}>{label.format(day)}</text>}</g>)}
          {accounts.map((account) => (
            <g key={account}>
              <path d={`M${left} ${y(account)}H${width}`} stroke="#D5D7D1" />
              <text x="0" y={y(account) + 5} fontSize="14" fill={INK} fontWeight={rank(account) === 1 ? 400 : 600}>{cut(names.get(account) ?? `Account ${account}`, 27)}</text>
            </g>
          ))}
          {accounts.filter((account) => rank(account) === 1).map((account) => {
            const came = shown.find((p) => p.to_account_id === account), left_ = shown.findLast((p) => p.from_account_id === account);
            if (!came || !left_ || left_.occurred_at < came.occurred_at) return null;
            return <path key={account} d={`M${x(moment(came.occurred_at).getTime())} ${y(account)}H${x(moment(left_.occurred_at).getTime())}`} stroke={INK} strokeWidth="7" />;
          })}
          {[...shown].sort((a, b) => Number(a.is_alert) - Number(b.is_alert)).map((p) => {
            const spot = x(moment(p.occurred_at).getTime()), from = y(p.from_account_id), to = y(p.to_account_id), way = to > from ? 1 : -1;
            const color = flagColor(p.is_alert);
            return (
              <g key={p.transaction_id} fill={color}>
                <title>{`${p.from_owner} paid ${p.to_owner} ${usd(p.about_usd)}, ${at(p.occurred_at)}`}</title>
                <path d={`M${spot} ${from}V${to - 9 * way}`} stroke={color} strokeWidth={p.is_alert ? 2.5 : 1.5} />
                <path d={`M${spot - 4} ${to - 10 * way}h8l-4 ${7 * way}z`} />
                <circle cx={spot} cy={from} r="3.5" fill="#fff" stroke={color} strokeWidth="2" />
              </g>
            );
          })}
        </svg>
      </div>
      {moved.size > MAX_LINES && <p className="small" style={{ marginTop: 10 }}>Shows the {MAX_LINES} accounts that moved the most money. The table has all of them.</p>}
    </>
  );
}

export function TraceKey() {
  return <span className="key"><span><i style={{ background: RED }} />Flagged</span><span><i style={{ background: GREY }} />Not flagged</span><span><i style={{ background: INK }} />Time held</span></span>;
}

type Relay = { incoming: Payment; outgoing: Payment };
/** Money that came into an account and left it again. The closest amounts win. */
export function relay(payments: Payment[]): Relay | null {
  let best: (Relay & { gap: number }) | null = null;
  for (const incoming of payments) {
    for (const outgoing of payments) {
      if (incoming.to_account_id !== outgoing.from_account_id || outgoing.occurred_at < incoming.occurred_at || incoming === outgoing) continue;
      const gap = Math.abs(incoming.about_usd - outgoing.about_usd) / Math.max(incoming.about_usd, outgoing.about_usd, 1);
      if (!best || gap < best.gap) best = { incoming, outgoing, gap };
    }
  }
  return best;
}

export function Held({ payments }: { payments: Payment[] }) {
  const pair = relay(payments);
  if (!pair) return <Amounts payments={payments} />;
  const { incoming, outgoing } = pair, a = 110, b = 710;
  const held = hoursBetween(incoming.occurred_at, outgoing.occurred_at);
  const start = moment(incoming.occurred_at), px = (hour: number) => a + ((b - a) * hour) / Math.max(held, 0.01);
  const step = [1, 3, 6, 12, 24].find((size) => held / size <= 6) ?? 24;
  const clock = start.getUTCHours() + start.getUTCMinutes() / 60, marks: number[] = [];
  for (let hour = Math.ceil(clock / step) * step; hour - clock < held; hour += step) marks.push(hour);
  return (
    <div className="wide">
      <svg role="img" aria-label={`${incoming.to_owner} received ${usd(incoming.about_usd)} on ${at(incoming.occurred_at)} and sent ${usd(outgoing.about_usd)} on ${at(outgoing.occurred_at)}, after ${held.toFixed(1)} hours.`} viewBox="0 0 820 156" width="100%">
        <path d="M20 70H800" stroke={RAIL} /><path d={`M${a} 70H${b}`} stroke={INK} strokeWidth="12" />
        <path d={`M${a} 48V92`} stroke={flagColor(incoming.is_alert)} strokeWidth="3" /><path d={`M${b} 48V92`} stroke={flagColor(outgoing.is_alert)} strokeWidth="3" />
        <g fontSize="14" fill={INK} textAnchor="middle">
          <text x={a} y="20" fontWeight="600">{usd(incoming.about_usd)} in</text><text x={b} y="20" fontWeight="600">{usd(outgoing.about_usd)} out</text>
          <text x={a} y="39">{at(incoming.occurred_at)}</text><text x={b} y="39">{at(outgoing.occurred_at)}</text>
          <text x={(a + b) / 2} y="56" fontWeight="600">Held for {held.toFixed(1)} hours</text>
        </g>
        <g fontSize="13" fill={QUIET} textAnchor="middle">
          {marks.map((hour) => <g key={hour}><path d={`M${px(hour - clock)} 112v6`} stroke="#85898E" /><text x={px(hour - clock)} y="136">{String(hour % 24).padStart(2, "0")}:00</text></g>)}
        </g>
      </svg>
    </div>
  );
}

export function Amounts({ payments }: { payments: Payment[] }) {
  const shown = [...payments].sort((a, b) => b.about_usd - a.about_usd).slice(0, 10);
  const top = Math.max(...shown.map((p) => p.about_usd), 1);
  return (
    <div>
      {shown.map((p) => (
        <div className="brow" key={p.transaction_id}>
          <span>{p.from_owner} to {p.to_owner}</span>
          <i aria-hidden="true" style={{ width: `${(100 * p.about_usd) / top}%`, background: flagColor(p.is_alert) }} />
          <b>{usd(p.about_usd)}</b>
        </div>
      ))}
      <span className="key" style={{ marginTop: 8 }}><span><i style={{ background: RED }} />Flagged</span><span><i style={{ background: GREY }} />Not flagged</span></span>
    </div>
  );
}

type Side = { account: number; name: string; money: number; flagged: boolean };
function sides(payments: Payment[], side: "from" | "to"): Side[] {
  const found = new Map<number, Side>();
  for (const p of payments) {
    const account = side === "from" ? p.from_account_id : p.to_account_id;
    const one = found.get(account) ?? { account, name: side === "from" ? p.from_owner : p.to_owner, money: 0, flagged: false };
    found.set(account, { ...one, money: one.money + p.about_usd, flagged: one.flagged || p.is_alert });
  }
  return [...found.values()].sort((a, b) => b.money - a.money);
}

/** The largest of three or more parts, if it holds at least half of the money. The number of lines alone would hide that. */
export function mostOf(parts: { name: string; money: number }[]): { name: string; share: string } | null {
  const sum = parts.reduce((total, part) => total + part.money, 0), top = [...parts].sort((a, b) => b.money - a.money)[0];
  if (parts.length < 3 || !top || top.money < sum / 2) return null;
  const percent = (100 * top.money) / sum;
  return { name: top.name, share: percent >= 99.95 ? "More than 99.9%" : `${percent.toFixed(1)}%` };
}

const Wider = () => <p className="small" style={{ marginTop: 8 }}>Thicker means more money. The thinnest lines are drawn wider than their true size so that you can see them.</p>;

/** Bands from many to one, or from one to many. A wider band is more money. */
export function Fan({ payments, into }: { payments: Payment[]; into: boolean }) {
  const hubs = sides(payments, into ? "to" : "from");
  const busiest = hubs.map((hub) => ({ hub, own: payments.filter((p) => (into ? p.to_account_id : p.from_account_id) === hub.account) })).sort((a, b) => b.own.length - a.own.length)[0];
  if (!busiest) return null;
  const all = sides(busiest.own, into ? "from" : "to"), ends = all.slice(0, 10);
  const sum = ends.reduce((total, end) => total + end.money, 0) || 1;
  const least = 1.5, scale = 90 / sum, most = mostOf(all);
  const wide = (money: number) => Math.max(least, money * scale), room = (money: number) => Math.max(32, wide(money) + 10);
  const high = Math.max(100, ends.reduce((total, end) => total + room(end.money), 0));
  let next = (high - ends.reduce((total, end) => total + room(end.money), 0)) / 2;
  const joined = ends.reduce((total, end) => total + wide(end.money), 0);
  let mid = high / 2 - joined / 2;
  return (
    <div className="wide">
      {most && <p style={{ marginBottom: 10 }}><b>{most.share}</b> of the money {into ? "came from" : "went to"} <b>{most.name}</b>.</p>}
      <svg role="img" aria-label={`${busiest.hub.name} ${into ? "received money from" : "sent money to"} ${all.length} accounts, ${usd(busiest.hub.money)} in total.`} viewBox={`0 0 820 ${high + 8}`} width="100%">
        {ends.map((end) => {
          const w = wide(end.money), y = next + room(end.money) / 2, hub = mid + w / 2;
          mid += w;
          next += room(end.money);
          const path = into ? `M250 ${y}C430 ${y} 400 ${hub} 580 ${hub}` : `M240 ${hub}C420 ${hub} 390 ${y} 570 ${y}`;
          return (
            <g key={end.account}>
              <path d={path} fill="none" stroke={flagColor(end.flagged)} strokeWidth={w} />
              <text x={into ? 240 : 580} y={y + 5} fontSize="14" fill={INK} textAnchor={into ? "end" : "start"}>{cut(end.name, 20)}  {usd(end.money)}</text>
            </g>
          );
        })}
        <text x={into ? 592 : 228} y={high / 2 - 2} fontSize="14" fontWeight="600" fill={INK} textAnchor={into ? "start" : "end"}>{cut(busiest.hub.name, 26)}</text>
        <text x={into ? 592 : 228} y={high / 2 + 17} fontSize="14" fill={INK} textAnchor={into ? "start" : "end"}>{usd(busiest.hub.money)} {into ? "in" : "out"}</text>
      </svg>
      {ends.some((end) => end.money * scale < least) && <Wider />}
      {all.length > ends.length && <p className="small">Shows the 10 largest of {all.length} accounts.</p>}
    </div>
  );
}

/** One account pays several, and all of them pay the same last account. */
export function Split({ payments }: { payments: Payment[] }) {
  const from = new Set(payments.map((p) => p.from_account_id)), to = new Set(payments.map((p) => p.to_account_id));
  const firsts = payments.filter((p) => !to.has(p.from_account_id)), lasts = payments.filter((p) => !from.has(p.to_account_id));
  const middles = sides(firsts, "to").map((one) => ({ ...one, out: lasts.filter((p) => p.from_account_id === one.account).reduce((sum, p) => sum + p.about_usd, 0) })).filter((one) => one.out > 0);
  const source = firsts[0], sink = lasts[0];
  if (!source || !sink || !middles.length) return <Amounts payments={payments} />;
  const sumIn = middles.reduce((sum, one) => sum + one.money, 0), sumOut = middles.reduce((sum, one) => sum + one.out, 0);
  const least = 1.6, scale = 60 / Math.max(sumIn, sumOut), px = (money: number) => Math.max(least, money * scale), most = mostOf(middles);
  const high = Math.max(130, middles.length * 42);
  let a = high / 2 - (sumIn * scale) / 2, b = high / 2 - (sumOut * scale) / 2;
  return (
    <div className="wide">
      {most && <p style={{ marginBottom: 10 }}><b>{most.share}</b> of the money went through <b>{most.name}</b>.</p>}
      <svg role="img" aria-label={`${source.from_owner} sent ${usd(sumIn)} to ${middles.length} accounts, and they sent ${usd(sumOut)} to ${sink.to_owner}.`} viewBox={`0 0 820 ${high + 40}`} width="100%">
        <text x="0" y="14" fontSize="14" fontWeight="600" fill={INK}>{cut(source.from_owner, 28)} sent {usd(sumIn)}</text>
        <text x="820" y="14" fontSize="14" fontWeight="600" fill={INK} textAnchor="end">{cut(sink.to_owner, 28)} received {usd(sumOut)}</text>
        <g transform="translate(0 30)">
          {middles.map((one, i) => {
            const y = 24 + i * ((high - 40) / Math.max(middles.length - 1, 1)), wi = px(one.money), wo = px(one.out), ya = a + wi / 2, yb = b + wo / 2;
            a += wi; b += wo;
            return (
              <g key={one.account} fill="none" stroke={INK}>
                <path d={`M0 ${ya}C150 ${ya} 150 ${y} 300 ${y}`} strokeWidth={wi} /><path d={`M298 ${y}H522`} strokeWidth={Math.max(wi, wo)} /><path d={`M520 ${y}C670 ${y} 670 ${yb} 820 ${yb}`} strokeWidth={wo} />
                <text x="410" y={y - Math.max(wi, wo) / 2 - 6} fontSize="14" fill={INK} stroke="none" textAnchor="middle">{cut(one.name, 26)}</text>
              </g>
            );
          })}
        </g>
      </svg>
      {middles.some((one) => Math.min(one.money, one.out) * scale < least) && <Wider />}
    </div>
  );
}

export function Loop({ payments }: { payments: Payment[] }) {
  const size = payments.length, cx = 410, cy = 150, r = 100;
  const spot = (i: number) => { const angle = (2 * Math.PI * i) / size - Math.PI / 2; return [cx + r * Math.cos(angle), cy + r * Math.sin(angle), Math.cos(angle)] as const; };
  return (
    <div className="wide">
      <svg role="img" aria-label={`A loop of ${size} payments that ends where it started. The table below lists them in order.`} viewBox="0 0 820 300" width="100%">
        {payments.map((p, i) => {
          const [x1, y1, side] = spot(i), [x2, y2] = spot(i + 1), way = Math.atan2(y2 - y1, x2 - x1);
          const ex = x2 - 13 * Math.cos(way), ey = y2 - 13 * Math.sin(way), color = flagColor(p.is_alert);
          return (
            <g key={p.transaction_id}>
              <path d={`M${x1} ${y1}L${ex} ${ey}`} stroke={color} strokeWidth="3" />
              <path d="M0 0l-11 -6v12z" fill={color} transform={`translate(${ex + 4 * Math.cos(way)} ${ey + 4 * Math.sin(way)}) rotate(${(way * 180) / Math.PI})`} />
              <circle cx={x1} cy={y1} r="7" fill="#fff" stroke={INK} strokeWidth="3" />
              <text x={x1 + (Math.abs(side) < 0.2 ? 0 : side > 0 ? 16 : -16)} y={y1 + (Math.abs(side) < 0.2 ? (y1 < cy ? -16 : 28) : 5)} fontSize="14" fill={INK} textAnchor={Math.abs(side) < 0.2 ? "middle" : side > 0 ? "start" : "end"}>
                {i + 1}. {cut(p.from_owner, 24)}, {usd(p.about_usd)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

const amount = (value: unknown) => (typeof value === "number" ? value : 0);
export function InOut({ view, names }: { view: View; names: Map<number, string> }) {
  const top = Math.max(1, ...view.facts.flatMap((set) => [amount(set.facts.about_usd_in), amount(set.facts.about_usd_out)]));
  return (
    <div className="stack" style={{ gap: 14 }}>
      {view.facts.map((set, i) => (
        <div key={i}>
          <b>{names.get(set.account_id ?? 0) ?? "This account"}</b>
          {([["Money in", "about_usd_in", GREY], ["Money out", "about_usd_out", INK]] as const).map(([name, key, color]) => (
            <div className="brow" key={key}><span>{name}</span><i aria-hidden="true" style={{ width: `${(100 * amount(set.facts[key])) / top}%`, background: color }} /><b>{usd(amount(set.facts[key]))}</b></div>
          ))}
        </div>
      ))}
      <p className="small">Covers the 72 hours before the first flagged payment, and the time since.</p>
    </div>
  );
}
