"""Find shapes in a payment network that are common in laundering, and also in normal business."""

from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import timedelta

from spur.tools.snapshot import Payment

MAX_LOOP = 12
RELAY_LIMIT = timedelta(hours=72)
RELAY_GAP = 0.1


@dataclass(frozen=True)
class Shape:
    name: str
    account: int
    size: int
    payments: list[Payment]


@dataclass(frozen=True)
class Relay:
    """An account received one payment and sent on a similar amount soon after."""

    incoming: Payment
    outgoing: Payment

    @property
    def hours(self) -> float:
        waited = self.outgoing.occurred_at - self.incoming.occurred_at
        return round(waited.total_seconds() / 3600, 1)

    @property
    def gap(self) -> float:
        """The difference between the amounts as a part of the larger one."""
        amounts = self.incoming.usd, self.outgoing.usd
        return abs(amounts[0] - amounts[1]) / max(amounts) if max(amounts) else 1.0


def widest(payments: list[Payment], outgoing: bool) -> Shape | None:
    """The account with the most different receivers (or senders)."""
    sides: dict[int, dict[int, Payment]] = defaultdict(dict)
    for p in payments:
        mine, other = (p.from_account_id, p.to_account_id)[:: 1 if outgoing else -1]
        sides[mine].setdefault(other, p)
    if not sides:
        return None
    account = max(sides, key=lambda key: (len(sides[key]), -key))
    found = list(sides[account].values())
    return Shape("fan-out" if outgoing else "fan-in", account, len(found), found)


def routes_from(payments: list[Payment], start: Payment, forward: bool) -> dict[int, list[Payment]]:
    """The shortest route that money could take from the receiver to each account later on.

    Backwards, the shortest route from each account to the sender earlier on, last payment first.
    Payments must be in time order. Each is used once: it leaves its list when it is reached.
    """
    waiting: dict[int, list[Payment]] = defaultdict(list)
    for p in payments if forward else reversed(payments):
        waiting[p.from_account_id if forward else p.to_account_id].append(p)
    first = start.to_account_id if forward else start.from_account_id
    routes: dict[int, list[Payment]] = {first: []}
    queue = deque([(first, start.occurred_at, routes[first])])
    while queue:
        account, moment, route = queue.popleft()
        onward = waiting[account]
        while onward and (
            onward[-1].occurred_at >= moment if forward else onward[-1].occurred_at <= moment
        ):
            p = onward.pop()
            reached = p.to_account_id if forward else p.from_account_id
            longer = [*route, p]
            routes.setdefault(reached, longer)
            if len(longer) < MAX_LOOP - 1:
                queue.append((reached, p.occurred_at, longer))
    return routes


def cycle(payments: list[Payment], through: Payment) -> Shape | None:
    """The shortest loop, in time order, that contains this payment. It may start at any account.

    Nothing is returned if that is only two payments back and forth, which is normal business.
    """
    after = routes_from(payments, through, forward=True)
    before = routes_from(payments, through, forward=False)
    shared = after.keys() & before.keys()
    if not shared:
        return None
    account = min(shared, key=lambda key: (len(after[key]) + len(before[key]), key))
    loop = [*reversed(before[account]), through, *after[account]]
    return Shape("cycle", account, len(loop), loop) if 3 <= len(loop) <= MAX_LOOP else None


def gather_scatter(payments: list[Payment], account: int) -> Shape | None:
    """Several senders pay one account, which then pays several other accounts."""
    incoming: dict[int, Payment] = {}
    for p in payments:
        if p.to_account_id == account:
            incoming.setdefault(p.from_account_id, p)
    if len(incoming) < 2:
        return None
    second = sorted(p.occurred_at for p in incoming.values())[1]
    outgoing: dict[int, Payment] = {}
    for p in payments:
        if p.from_account_id == account and p.occurred_at >= second:
            outgoing.setdefault(p.to_account_id, p)
    size = min(len(incoming), len(outgoing))
    if size < 2:
        return None
    return Shape("gather-scatter", account, size, [*incoming.values(), *outgoing.values()])


def scatter_gather(payments: list[Payment], source: int) -> Shape | None:
    """One account pays several others, which then pay the same final account."""
    middles: dict[int, Payment] = {}
    for p in payments:
        if p.from_account_id == source:
            middles.setdefault(p.to_account_id, p)
    ends: dict[int, dict[int, Payment]] = defaultdict(dict)
    for p in payments:
        first = middles.get(p.from_account_id)
        if first and p.to_account_id != source and p.occurred_at >= first.occurred_at:
            ends[p.to_account_id].setdefault(p.from_account_id, p)
    if not ends:
        return None
    sink = max(ends, key=lambda key: (len(ends[key]), -key))
    if len(ends[sink]) < 2:
        return None
    found = [p for middle, last in ends[sink].items() for p in (middles[middle], last)]
    return Shape("scatter-gather", source, len(ends[sink]), found)


def longest_chain(payments: list[Payment]) -> Shape | None:
    """The longest run of payments in which each receiver later pays the next account.

    Payments are taken in time order, so one pass is enough.
    """
    best: dict[int, list[Payment]] = {}
    longest: list[Payment] = []
    for p in payments:
        before = best.get(p.from_account_id, [])
        if any(p.to_account_id in (q.from_account_id, q.to_account_id) for q in before):
            continue
        chain = [*before, p]
        if len(chain) > len(best.get(p.to_account_id, [])):
            best[p.to_account_id] = chain
        if len(chain) > len(longest):
            longest = chain
    return Shape("chain", longest[0].from_account_id, len(longest), longest) if longest else None


def shared_receivers(payments: list[Payment]) -> Shape | None:
    """Two senders that pay at least two of the same accounts, as in a bipartite scheme."""
    receivers: dict[int, dict[int, Payment]] = defaultdict(dict)
    for p in payments:
        receivers[p.from_account_id].setdefault(p.to_account_id, p)
    best: Shape | None = None
    senders = sorted(receivers)
    for index, one in enumerate(senders):
        for other in senders[index + 1 :]:
            common = sorted(receivers[one].keys() & receivers[other].keys())
            if len(common) >= 2 and (best is None or len(common) > best.size):
                found = [receivers[side][account] for account in common for side in (one, other)]
                best = Shape("bipartite", one, len(common), found)
    return best


def find_shapes(flagged: list[Payment], nearby: list[Payment], members: set[int]) -> list[Shape]:
    """Most shapes use flagged payments only, because any busy account has fans.

    A loop needs only one flagged payment. The rest may be any nearby payments, before or after.
    """
    shapes: list[Shape] = []
    for outgoing in (False, True):
        fan = widest(flagged, outgoing)
        if fan and fan.size >= 3:
            shapes.append(fan)
    chain = longest_chain(flagged)
    if chain and chain.size >= 3:
        shapes.append(chain)
    if shared := shared_receivers(flagged):
        shapes.append(shared)
    loops = [found for p in flagged if (found := cycle(nearby, p))]
    if loops:
        shapes.append(min(loops, key=lambda shape: shape.size))
    for search in (gather_scatter, scatter_gather):
        found = [shape for account in sorted(members) if (shape := search(flagged, account))]
        if found:
            shapes.append(max(found, key=lambda shape: shape.size))
    return shapes


def find_relays(payments: list[Payment], flagged: set[int]) -> list[Relay]:
    """Relays with at least one flagged payment, the closest amounts first.

    Each payment is used at most once as money in and once as money out. Money that goes straight
    back to the account it came from is not a relay.
    """
    arriving: dict[int, list[Payment]] = defaultdict(list)
    leaving: dict[int, list[Payment]] = defaultdict(list)
    for p in payments:
        arriving[p.to_account_id].append(p)
        leaving[p.from_account_id].append(p)
    possible: dict[tuple[int, int], Relay] = {}
    for p in payments:
        if p.transaction_id not in flagged:
            continue
        pairs = [(p, later) for later in leaving[p.to_account_id]]
        pairs += [(earlier, p) for earlier in arriving[p.from_account_id]]
        for one, two in pairs:
            in_time = timedelta(0) <= two.occurred_at - one.occurred_at <= RELAY_LIMIT
            if in_time and two.to_account_id != one.from_account_id:
                relay = Relay(one, two)
                if relay.gap <= RELAY_GAP:
                    possible[one.transaction_id, two.transaction_id] = relay
    received: set[int] = set()
    sent: set[int] = set()
    relays = []
    for key in sorted(possible, key=lambda k: (round(possible[k].gap, 3), possible[k].hours, k)):
        if key[0] not in received and key[1] not in sent:
            received.add(key[0])
            sent.add(key[1])
            relays.append(possible[key])
    return relays
