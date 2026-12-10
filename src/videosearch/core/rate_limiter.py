from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse


class AntiCrawlCircuitOpenError(RuntimeError):
    """Raised when a target domain trips CAPTCHA / AUTH_REQUIRED / 429 protection."""


@dataclass
class DomainPolicy:
    min_interval_sec: float = 1.8
    jitter_max_sec: float = 1.2
    max_consecutive_blocks: int = 2
    cooldown_sec: float = 180.0


DEFAULT_DOMAIN_POLICIES: dict[str, DomainPolicy] = {
    "xiaohongshu.com": DomainPolicy(min_interval_sec=2.6, jitter_max_sec=1.6, max_consecutive_blocks=2, cooldown_sec=300.0),
    "douyin.com": DomainPolicy(min_interval_sec=2.6, jitter_max_sec=1.6, max_consecutive_blocks=2, cooldown_sec=300.0),
    "tiktok.com": DomainPolicy(min_interval_sec=2.2, jitter_max_sec=1.4, max_consecutive_blocks=2, cooldown_sec=240.0),
    "facebook.com": DomainPolicy(min_interval_sec=2.4, jitter_max_sec=1.5, max_consecutive_blocks=2, cooldown_sec=240.0),
    "bilibili.com": DomainPolicy(min_interval_sec=0.8, jitter_max_sec=0.6, max_consecutive_blocks=3, cooldown_sec=120.0),
    "youtube.com": DomainPolicy(min_interval_sec=0.8, jitter_max_sec=0.6, max_consecutive_blocks=3, cooldown_sec=120.0),
}


@dataclass
class _DomainState:
    last_request_ts: float = 0.0
    consecutive_blocks: int = 0
    circuit_open_until: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock)


class DomainAntiCrawlGuard:
    """Centralized per-domain token-bucket pacing, humanized jitter, and CAPTCHA/429 circuit-breaker.

    Guarantees we never hammer external websites or attempt to brute-force / bypass anti-bot gates.
    """

    def __init__(self) -> None:
        self._states: dict[str, _DomainState] = {}
        self._global_lock = threading.Lock()

    def _resolve_domain(self, domain_or_url: str) -> str:
        raw = (domain_or_url or "").strip().lower()
        if "://" in raw:
            raw = urlparse(raw).netloc.lower()
        for key in DEFAULT_DOMAIN_POLICIES:
            if raw == key or raw.endswith("." + key):
                return key
        return raw or "generic"

    def _get_state(self, domain_key: str) -> _DomainState:
        with self._global_lock:
            if domain_key not in self._states:
                self._states[domain_key] = _DomainState()
            return self._states[domain_key]

    def is_blocked(self, domain_or_url: str) -> bool:
        domain_key = self._resolve_domain(domain_or_url)
        state = self._get_state(domain_key)
        with state.lock:
            return time.monotonic() < state.circuit_open_until

    def acquire(self, domain_or_url: str) -> None:
        domain_key = self._resolve_domain(domain_or_url)
        policy = DEFAULT_DOMAIN_POLICIES.get(domain_key, DomainPolicy())
        state = self._get_state(domain_key)

        with state.lock:
            now = time.monotonic()
            if now < state.circuit_open_until:
                remain = int(state.circuit_open_until - now)
                raise AntiCrawlCircuitOpenError(
                    f"站点 [{domain_key}] 处于反爬冷却保护期（剩余 {remain}s），已自动停止请求以保护账号与 IP。"
                )

            target_wait = policy.min_interval_sec + random.uniform(0.05, policy.jitter_max_sec)
            elapsed = now - state.last_request_ts
            if state.last_request_ts > 0 and elapsed < target_wait:
                time.sleep(target_wait - elapsed)
            state.last_request_ts = time.monotonic()

    def report_success(self, domain_or_url: str) -> None:
        domain_key = self._resolve_domain(domain_or_url)
        state = self._get_state(domain_key)
        with state.lock:
            state.consecutive_blocks = 0

    def report_block_or_challenge(self, domain_or_url: str, reason: str = "HTTP 429/Challenge") -> None:
        domain_key = self._resolve_domain(domain_or_url)
        policy = DEFAULT_DOMAIN_POLICIES.get(domain_key, DomainPolicy())
        state = self._get_state(domain_key)
        with state.lock:
            state.consecutive_blocks += 1
            if state.consecutive_blocks >= policy.max_consecutive_blocks:
                state.circuit_open_until = time.monotonic() + policy.cooldown_sec
                raise AntiCrawlCircuitOpenError(
                    f"站点 [{domain_key}] 触发风控或登录挑战（{reason}），熔断器已开启冷却 {int(policy.cooldown_sec)}s。"
                )


anti_crawl_guard = DomainAntiCrawlGuard()
