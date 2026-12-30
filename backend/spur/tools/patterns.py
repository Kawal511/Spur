"""Find shapes in a payment network that are common in laundering, and also in normal business."""

from collections import defaultdict, deque
from dataclasses import dataclass

from spur.tools.snapshot import Payment

MAX_HOPS = 6


@dataclass(frozen=True)
class Shape:
    name: str
    account: int
    size: int
    payments: list[Payment]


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


def cycle(payments: list[Payment], start: Payment) -> Shape | None:
    """The shortest later route by which money could return to the first sender."""
    leaving: dict[int, list[Payment]] = defaultdict(list)
    for p in payments:
        leaving[p.from_account_id].append(p)
    routes = deque([[start]])
    earliest = {start.to_account_id: start.occurred_at}
    while routes:
        route = routes.popleft()
        last = route[-1]
        for p in leaving[last.to_account_id]:
            if p.occurred_at < last.occurred_at or p.transaction_id == last.transaction_id:
                continue
            if p.to_account_id == start.from_account_id:
                return Shape("cycle", start.from_account_id, len(route) + 1, [*route, p])
            known = earliest.get(p.to_account_id)
            if len(route) + 1 < MAX_HOPS and (known is None or p.occurred_at < known):
                earliest[p.to_account_id] = p.occurred_at
                routes.append([*route, p])
    return None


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

    Money returning to its sender is searched for in all nearby payments, after a flagged one.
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
