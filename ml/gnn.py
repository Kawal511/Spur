"""A small graph neural network that can only look backwards in time.

For each payment it reads the latest earlier payments of the sender and the receiver, and then the
latest earlier payments of the accounts on the other side of those. Everything stays on the GPU
and neighbours are found by binary search, so it fits in 4 GB.

Two ideas come from Multi-GNN (arXiv 2306.11586) and MEGA-GNN (arXiv 2412.00241): group payments by
partner, so five payments from one account look different from one payment each from five accounts,
and mark events that involve the accounts being scored, which reveals cycles and shared partners.
"""

import time
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import torch
from torch import nn

from ml.data import FIRST_MINUTE, LABEL_FILE, MINUTES_PER_DAY, TRAIN, TUNE
from ml.features import FORMATS, UNITS_PER_USD
from ml.metrics import pr_auc

FIRST_HOP, SECOND_HOP = 20, 10
WIDTH = 64
MINUTE_SPAN = 1 << 16


@dataclass
class Graph:
    """Payments, plus every account's events sorted by account and then by minute."""

    sender: torch.Tensor
    receiver: torch.Tensor
    minute: torch.Tensor
    traits: torch.Tensor
    currency: torch.Tensor
    event_key: torch.Tensor
    event_payment: torch.Tensor
    event_other: torch.Tensor
    event_direction: torch.Tensor

    @property
    def device(self) -> torch.device:
        return self.minute.device


def make_graph(
    sender: np.ndarray, receiver: np.ndarray, minute: np.ndarray, traits: np.ndarray, device: str,
    currency: np.ndarray | None = None,
) -> Graph:  # fmt: skip
    """Direction is 0 for money out, 1 for money in and 2 for a move within one account."""
    own = sender == receiver
    index = np.arange(len(sender))
    account = np.concatenate([sender, receiver[~own]]).astype(np.int64)
    payment = np.concatenate([index, index[~own]])
    other = np.concatenate([receiver, sender[~own]])
    direction = np.concatenate([np.where(own, 2, 0), np.ones((~own).sum(), dtype=np.int64)])
    key = account * MINUTE_SPAN + minute[payment]
    order = np.argsort(key, kind="stable")
    if currency is None:
        currency = np.zeros(len(sender))

    def put(values: np.ndarray, kind: torch.dtype) -> torch.Tensor:
        return torch.as_tensor(np.ascontiguousarray(values), dtype=kind, device=device)

    return Graph(
        put(sender, torch.int64), put(receiver, torch.int64), put(minute, torch.int64),
        put(traits, torch.float16), put(currency, torch.int8), put(key[order], torch.int64),
        put(payment[order], torch.int32), put(other[order], torch.int32),
        put(direction[order], torch.int8),
    )  # fmt: skip


def load_graph(transactions: Path, accounts: Path, device: str) -> tuple[Graph, np.ndarray]:
    """Read payments in transaction ID order. Returns the graph and the IDs."""
    flags = ", ".join(
        f"(t.payment_format = '{name}')::FLOAT AS f{i}" for i, name in enumerate(FORMATS)
    )
    with duckdb.connect() as duck:
        rows = duck.execute(
            f"""WITH rates AS (
                    SELECT unnest(?::VARCHAR[]) AS currency, unnest(?::DOUBLE[]) AS units)
                SELECT t.transaction_id AS id, t.from_account_id AS s, t.to_account_id AS r,
                    epoch(t.occurred_at)::BIGINT // 60 AS minute,
                    list_position(?::VARCHAR[], t.paid_currency) AS currency,
                    (ln(t.amount_paid::DOUBLE / units + 1) / 10)::FLOAT AS size, {flags},
                    (t.paid_currency <> t.received_currency)::FLOAT AS crossed,
                    (f.bank_id = d.bank_id)::FLOAT AS same_bank,
                    (f.entity_id = d.entity_id)::FLOAT AS same_owner
                FROM read_parquet(?) t JOIN rates ON currency = t.paid_currency
                JOIN read_parquet(?) f ON f.account_id = t.from_account_id
                JOIN read_parquet(?) d ON d.account_id = t.to_account_id
                ORDER BY id""",  # noqa: S608
            [
                list(UNITS_PER_USD),
                list(UNITS_PER_USD.values()),
                list(UNITS_PER_USD),
                transactions.as_posix(),
                accounts.as_posix(),
                accounts.as_posix(),
            ],  # fmt: skip
        ).fetchnumpy()
    names = ["size", *[f"f{i}" for i in range(len(FORMATS))], "crossed", "same_bank", "same_owner"]
    traits = np.stack([rows[name] for name in names], axis=1)
    graph = make_graph(rows["s"], rows["r"], rows["minute"] - FIRST_MINUTE, traits, device,
                       rows["currency"])  # fmt: skip
    return graph, rows["id"]


def latest_events(
    graph: Graph, account: torch.Tensor, minute: torch.Tensor, count: int
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
    """Find each account's last events before a minute: other account, traits, mask and payment.

    The search stops at the first event of the given minute, so that minute itself is excluded.
    Empty places point at event 0 and have a False mask.
    """
    end = torch.searchsorted(graph.event_key, account * MINUTE_SPAN + minute)
    place = end[..., None] - 1 - torch.arange(count, device=graph.device)
    safe = place.clamp(min=0)
    mask = (place >= 0) & (graph.event_key[safe] // MINUTE_SPAN == account[..., None])
    payment = graph.event_payment[safe].long()
    age = (minute[..., None] - graph.minute[payment]).clamp(min=0).float()
    direction = nn.functional.one_hot(graph.event_direction[safe].long(), 3).float()
    recency = torch.stack([torch.log1p(age) / 10, torch.exp(-age / 60), torch.exp(-age / 1440)], -1)
    traits = torch.cat([graph.traits[payment].float(), direction, recency], -1)
    return graph.event_other[safe].long(), traits * mask[..., None], mask, payment


class Gather(nn.Module):
    """Summarise a set of events by their mean, maximum, spread and number."""

    def __init__(self, inputs: int) -> None:
        super().__init__()
        self.each = nn.Sequential(
            nn.Linear(inputs, WIDTH), nn.GELU(), nn.Linear(WIDTH, WIDTH), nn.GELU()
        )
        self.join = nn.Sequential(nn.Linear(WIDTH * 3 + 1, WIDTH), nn.GELU(), nn.LayerNorm(WIDTH))

    def forward(self, events: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
        hidden = self.each(events) * mask[..., None]
        count = mask.sum(-1, keepdim=True).float()
        mean = hidden.sum(-2) / count.clamp(min=1)
        spread = ((hidden - mean[..., None, :]) ** 2 * mask[..., None]).sum(-2) / count.clamp(min=1)
        largest = hidden.masked_fill(~mask[..., None], -1e4).amax(-2) * (count > 0)
        return self.join(torch.cat([mean, largest, (spread + 1e-6).sqrt(), count / 20], -1))


class ByPartner(nn.Module):
    """Let each event see the other events with the same partner, then count partners equally."""

    def __init__(self, inputs: int) -> None:
        super().__init__()
        self.each = nn.Sequential(nn.Linear(inputs, WIDTH), nn.GELU())
        self.gather = Gather(WIDTH * 2 + 2)
        self.partners = nn.Sequential(nn.Linear(WIDTH + 1, WIDTH), nn.GELU())
        self.join = nn.Sequential(nn.Linear(WIDTH * 2, WIDTH), nn.GELU(), nn.LayerNorm(WIDTH))

    def forward(
        self, events: torch.Tensor, partner: torch.Tensor, mask: torch.Tensor
    ) -> torch.Tensor:
        hidden = self.each(events) * mask[..., None]
        alike = (partner[..., None] == partner[..., None, :]) & mask[..., None] & mask[..., None, :]
        alike = alike.to(hidden.dtype)
        count = alike.sum(-1, keepdim=True).clamp(min=1)
        shared = alike @ hidden / count
        extra = torch.cat([1 / count, torch.log1p(count) / 3], -1) * mask[..., None]
        summary = self.gather(torch.cat([hidden, shared, extra], -1), mask)
        weight = mask[..., None] / count
        people = weight.sum(-2)
        average = (shared * weight).sum(-2) / people.clamp(min=1)
        return self.join(
            torch.cat([summary, self.partners(torch.cat([average, people / 20], -1))], -1)
        )


class BackwardGNN(nn.Module):
    def __init__(self, traits: int, dropout: float = 0.1) -> None:
        super().__init__()
        event = traits + 6
        self.outer = Gather(event + 5)
        self.inner = ByPartner(event + WIDTH + 5)
        self.output = nn.Sequential(
            nn.Linear(WIDTH * 2 + traits, WIDTH * 2), nn.GELU(), nn.Dropout(dropout),
            nn.Linear(WIDTH * 2, WIDTH), nn.GELU(), nn.Linear(WIDTH, 1),
        )  # fmt: skip

    def forward(self, graph: Graph, rows: torch.Tensor) -> torch.Tensor:
        """Both hops stop at the minute of the payment being scored."""
        minute = graph.minute[rows][:, None].expand(-1, 2)
        ends = torch.stack([graph.sender[rows], graph.receiver[rows]], 1)
        other, near, near_mask, paid = latest_events(graph, ends, minute, FIRST_HOP)
        later = minute[..., None].expand_as(other)
        far_other, far, far_mask, far_paid = latest_events(graph, other, later, SECOND_HOP)
        far_mask = far_mask & near_mask[..., None]
        near_notes = self.compare(graph, rows[:, None, None], paid, near_mask, [
            other == ends.flip(1)[..., None]
        ])  # fmt: skip
        far_notes = self.compare(graph, paid[..., None], far_paid, far_mask, [
            far_other == ends[:, 0, None, None, None], far_other == ends[:, 1, None, None, None],
        ])  # fmt: skip
        near_notes = nn.functional.pad(near_notes, (0, 1))
        neighbours = self.outer(torch.cat([far, far_notes], -1), far_mask)
        summary = self.inner(torch.cat([near, neighbours, near_notes], -1), other, near_mask)
        return self.output(torch.cat([summary.flatten(1), graph.traits[rows].float()], 1)).squeeze(
            1
        )

    @staticmethod
    def compare(
        graph: Graph, first: torch.Tensor, second: torch.Tensor, mask: torch.Tensor,
        flags: list[torch.Tensor],
    ) -> torch.Tensor:  # fmt: skip
        """Difference in size, a flag for nearly equal size, same currency, and any other flags."""
        gap = (graph.traits[second][..., 0].float() - graph.traits[first][..., 0].float()) * 10
        notes = [gap.clamp(-10, 10) / 5, torch.exp(-gap.abs() * 10),
                 graph.currency[first] == graph.currency[second], *flags]  # fmt: skip
        return torch.stack([note.float() for note in notes], -1) * mask[..., None]


@torch.no_grad()
def score_gnn(model: BackwardGNN, graph: Graph, rows: np.ndarray, batch: int = 4096) -> np.ndarray:
    model.eval()
    index = torch.as_tensor(rows, device=graph.device)
    with torch.autocast(
        graph.device.type, dtype=torch.float16, enabled=graph.device.type == "cuda"
    ):
        parts = [model(graph, part).float() for part in index.split(batch)]
    return torch.cat(parts).cpu().numpy()


def train_gnn(
    graph: Graph, y: np.ndarray, train: np.ndarray, tune: np.ndarray, epochs: int = 30,
    normal_per_epoch: int = 400_000, batch: int = 2048, patience: int = 6, seed: int = 7,
    repeat: int = 10, peak_rate: float = 4e-3, dropout: float = 0.1,
) -> tuple[BackwardGNN, list[dict[str, float]]]:  # fmt: skip
    """Each epoch sees every laundering row and a fresh sample of normal rows.

    The version with the best tuning-day score is returned.
    """
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    on_gpu = graph.device.type == "cuda"
    model = BackwardGNN(graph.traits.shape[1], dropout).to(graph.device)
    labels = torch.as_tensor(y, dtype=torch.float32, device=graph.device)
    launder, normal = train[y[train] == 1], train[y[train] == 0]
    size = min(normal_per_epoch, len(normal))
    steps = epochs * ((size + repeat * len(launder)) // batch + 1)
    optimiser = torch.optim.AdamW(model.parameters(), lr=2e-3, weight_decay=1e-3)
    schedule = torch.optim.lr_scheduler.OneCycleLR(optimiser, peak_rate, total_steps=steps)
    scaler = torch.amp.GradScaler(enabled=on_gpu)
    best, best_state, waited, log = -1.0, {}, 0, []
    for epoch in range(epochs):
        started = time.perf_counter()
        model.train()
        chosen = np.concatenate(
            [np.repeat(launder, repeat), rng.choice(normal, size, replace=False)]
        )
        rows = torch.as_tensor(rng.permutation(chosen), device=graph.device)
        for part in rows.split(batch):
            with torch.autocast(graph.device.type, dtype=torch.float16, enabled=on_gpu):
                output = model(graph, part)
            loss = nn.functional.binary_cross_entropy_with_logits(output.float(), labels[part])
            optimiser.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.unscale_(optimiser)
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(optimiser)
            scaler.update()
            schedule.step()
        value = pr_auc(y[tune], score_gnn(model, graph, tune))
        log.append({"epoch": epoch + 1, "day_7_pr_auc": value,
                    "seconds": round(time.perf_counter() - started, 1)})  # fmt: skip
        print(log[-1], flush=True)
        if value > best:
            best, waited = value, 0
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
        elif (waited := waited + 1) >= patience:
            break
    model.load_state_dict(best_state)
    return model, log


def load_labels(ids: np.ndarray, labels: Path = LABEL_FILE) -> np.ndarray:
    with duckdb.connect() as duck:
        found = duck.execute("SELECT transaction_id FROM read_parquet(?)", [labels.as_posix()])
        return np.isin(ids, found.fetchnumpy()["transaction_id"]).astype(np.int8)


def rows_in(graph: Graph, period: tuple[int, int]) -> np.ndarray:
    day = graph.minute.cpu().numpy() // MINUTES_PER_DAY + 1
    return np.flatnonzero((day >= period[0]) & (day <= period[1]))


SEEDS = (7, 8)
SETTINGS = {"repeat": 3, "dropout": 0.3}


def main(output: Path = Path("data/models/gnn.pt")) -> None:
    """Train one network per seed. Their average is steadier than either one alone."""
    folder = Path("data/processed")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    graph, ids = load_graph(folder / "transactions.parquet", folder / "accounts.parquet", device)
    y = load_labels(ids)
    output.parent.mkdir(parents=True, exist_ok=True)
    states = []
    for seed in SEEDS:
        train, tune = rows_in(graph, TRAIN), rows_in(graph, TUNE)
        model, _ = train_gnn(graph, y, train, tune, seed=seed, **SETTINGS)
        states.append(model.state_dict())
        torch.save({"states": states}, output)


if __name__ == "__main__":
    main()
