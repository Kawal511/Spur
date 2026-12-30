"""The only way to reach a language model: limits, retries, fallback, cache and a usage log."""

import hashlib
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID

from spur.db.connection import connect
from spur.llm.types import (
    BadReply,
    ModelBusy,
    ModelRefused,
    NoAccess,
    Provider,
    Reply,
    Request,
)

logger = logging.getLogger("spur.llm")
TRIES = 3
LONGEST_WAIT = 65.0
LARGEST_REQUEST = 6000
CHECKERS = {"claim checker", "report judge"}


@dataclass(frozen=True)
class Budget:
    """Prices in dollars per million tokens, and the most that may be spent with one provider."""

    input_price: float
    output_price: float
    limit: float

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input_price + output_tokens * self.output_price) / 1e6


@dataclass
class Limiter:
    """Keep requests and tokens in any 60 seconds below a provider's limits.

    Specialists run at the same time, so finding room and taking it is one locked step.
    """

    requests: int
    tokens: int
    clock: Callable[[], float]
    used: deque[list[float]] = field(default_factory=deque)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def wait(self, tokens: int) -> float:
        """Seconds until a request of this size is allowed."""
        now = self.clock()
        while self.used and now - self.used[0][0] >= 60:
            self.used.popleft()
        spent, count = sum(size for _, size in self.used), len(self.used)
        for moment, size in [[now - 60, 0], *self.used]:
            spent -= size
            count -= size > 0
            if count < self.requests and spent + tokens <= self.tokens:
                return max(0.0, moment + 60 - now)
        return 60.0

    def record(self, tokens: int) -> list[float]:
        entry = [self.clock(), max(1, tokens)]
        self.used.append(entry)
        return entry

    def take(self, tokens: int, sleep: Callable[[float], None]) -> list[float]:
        """Wait for room, then reserve it. The entry can be corrected once the size is known."""
        while True:
            with self.lock:
                pause = self.wait(tokens)
                if not pause:
                    return self.record(tokens)
            sleep(pause)


class ModelClient:
    """With fallback off, each agent keeps to one model, so an evaluation never mixes models."""

    def __init__(
        self,
        providers: list[Provider],
        db_name: str | None = None,
        use_cache: bool = True,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        fallback: bool = True,
        budgets: dict[str, Budget] | None = None,
    ) -> None:
        if not providers:
            raise ValueError("At least one model provider is needed")
        self.providers = providers
        self.db_name = db_name
        self.use_cache = use_cache
        self.sleep = sleep
        self.fallback = fallback
        self.budgets = budgets or {}
        self.limits = {
            p.name: Limiter(p.requests_per_minute, p.tokens_per_minute, clock) for p in providers
        }

    @property
    def request_limit(self) -> int:
        """The largest request, in estimated tokens. A generous provider gets no longer ones."""
        return min(LARGEST_REQUEST, *(p.tokens_per_minute - 2000 for p in self.providers))

    def order(self, agent: str) -> list[Provider]:
        """Checkers use the last provider first: a model often misses its own mistakes (D-053)."""
        order = self.providers[::-1] if agent in CHECKERS else self.providers
        return order if self.fallback else order[:1]

    def largest_request(self, agent: str) -> int:
        """The largest request, in estimated tokens, for the provider this agent uses first."""
        return self.order(agent)[0].tokens_per_minute - 2000

    def describe(self) -> list[str]:
        return [f"{p.name}:{p.model}" for p in self.providers]

    def ask(self, request: Request, run_id: UUID | None = None) -> Reply:
        """Try each provider in turn. Raise ModelBusy only when all of them must wait."""
        waits: list[float] = []
        refusals: list[str] = []
        for provider in self.order(request.agent):
            try:
                return self._ask_one(provider, request, run_id)
            except ModelBusy as busy:
                logger.warning("%s", busy)
                waits.append(busy.wait_seconds)
            except (ModelRefused, BadReply, NoAccess) as problem:
                if isinstance(problem, NoAccess) and not self.fallback:
                    raise
                logger.warning("%s", problem)
                refusals.append(str(problem))
        if waits:
            raise ModelBusy("No AI model is available right now", min(waits))
        raise ModelRefused("; ".join(refusals))

    def _ask_one(self, provider: Provider, request: Request, run_id: UUID | None) -> Reply:
        key = cache_key(provider, request)
        if self.use_cache and (saved := self._saved(key)):
            self._log(provider, request, saved, run_id, cached=True, milliseconds=0)
            return saved
        if self.spent(provider.name) >= self.limit_for(provider.name):
            raise NoAccess(f"The spending limit for {provider.name} is reached")
        size = request.estimated_tokens()
        if size > provider.tokens_per_minute:
            raise ModelRefused(f"The request is too large for {provider.name}")
        limiter = self.limits[provider.name]
        problem: ModelBusy | BadReply | None = None
        for attempt in range(TRIES):
            if isinstance(problem, ModelBusy):
                if problem.wait_seconds > LONGEST_WAIT:
                    raise problem
                self.sleep(problem.wait_seconds * 2**attempt / 2)
            entry = limiter.take(size, self.sleep)
            started = time.perf_counter()
            try:
                reply = provider.ask(request)
            except (ModelBusy, BadReply) as error:
                if isinstance(problem, BadReply) and isinstance(error, BadReply):
                    raise
                problem = error
                continue
            entry[1] = max(1, reply.input_tokens + reply.output_tokens)
            milliseconds = round((time.perf_counter() - started) * 1000)
            self._log(provider, request, reply, run_id, cached=False, milliseconds=milliseconds)
            if self.use_cache:
                self._save(key, reply)
            return reply
        assert problem is not None
        raise problem

    def limit_for(self, name: str) -> float:
        return self.budgets[name].limit if name in self.budgets else float("inf")

    def spent(self, name: str) -> float:
        """Dollars spent with a provider that has a budget. Answers from the cache cost nothing."""
        if name not in self.budgets:
            return 0.0
        with connect("app", self.db_name) as conn:
            used = conn.execute(
                """SELECT coalesce(sum(input_tokens), 0), coalesce(sum(output_tokens), 0)
                   FROM ops.llm_calls WHERE provider = %s AND NOT cached""",
                (name,),
            ).fetchone()
        return self.budgets[name].cost(*used)

    def _saved(self, key: str) -> Reply | None:
        with connect("app", self.db_name) as conn:
            row = conn.execute("SELECT reply FROM ops.llm_cache WHERE key = %s", (key,)).fetchone()
        return Reply.model_validate(row[0]) if row else None

    def _save(self, key: str, reply: Reply) -> None:
        with connect("app", self.db_name) as conn:
            conn.execute(
                "INSERT INTO ops.llm_cache (key, reply) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (key, reply.model_dump_json()),
            )

    def _log(
        self,
        provider: Provider,
        request: Request,
        reply: Reply,
        run_id: UUID | None,
        cached: bool,
        milliseconds: int,
    ) -> None:
        with connect("app", self.db_name) as conn:
            conn.execute(
                """INSERT INTO ops.llm_calls (run_id, agent, provider, model, cached,
                       input_tokens, output_tokens, milliseconds)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (run_id, request.agent, provider.name, provider.model, cached,
                 reply.input_tokens, reply.output_tokens, milliseconds),
            )  # fmt: skip


def cache_key(provider: Provider, request: Request) -> str:
    text = f"{provider.name}\n{provider.model}\n{request.model_dump_json()}"
    return hashlib.sha256(text.encode()).hexdigest()
