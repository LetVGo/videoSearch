from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_DOMESTIC_DIRECT_SUFFIXES: tuple[str, ...] = (
    "localhost",
    "127.0.0.1",
    "bilibili.com",
    "hdslb.com",
    "acgvideo.com",
    "b23.tv",
    "xiaohongshu.com",
    "xhslink.com",
    "xhscdn.com",
    "douyin.com",
    "iesdouyin.com",
    "douyinvod.com",
    "douyincdn.com",
    "byteimg.com",
    "1688.com",
    "alicdn.com",
    "taobao.com",
    "tmall.com",
    "jd.com",
    "360buyimg.com",
)


def _detect_windows_system_proxy() -> Optional[str]:
    """Read Windows WinInet system proxy dynamically without hardcoding any host or port."""
    if os.name != "nt":
        return None
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if not enabled:
                return None
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
            raw = str(server or "").strip()
            if not raw:
                return None
            # Handle multi-protocol format like "http=127.0.0.1:7890;https=127.0.0.1:7890"
            if ";" in raw or "=" in raw:
                parts = dict(
                    p.split("=", 1) for p in raw.split(";") if "=" in p
                )
                raw = parts.get("https") or parts.get("http") or next(iter(parts.values()), "")
            if not raw:
                return None
            if "://" not in raw:
                return f"http://{raw}"
            return raw
    except Exception:
        return None


def _find_binary(name: str, extra_candidates: list[Path]) -> Optional[str]:
    """Locate an executable on PATH or in discovered local runtime directories."""
    found = shutil.which(name)
    if found:
        return found
    for candidate in extra_candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _default_ffmpeg_candidates(exe_name: str) -> list[Path]:
    home = Path.home()
    candidates: list[Path] = [
        home / ".agent-reach-venv" / "Scripts" / exe_name,
        home / ".agent-reach-venv" / "bin" / exe_name,
    ]
    conda_roots: list[Optional[Path]] = [
        Path(os.environ["CONDA_PREFIX"]) if os.environ.get("CONDA_PREFIX") else None,
        Path(os.environ["MAMBA_ROOT_PREFIX"]) if os.environ.get("MAMBA_ROOT_PREFIX") else None,
        home / "miniconda3",
        home / "anaconda3",
        home / "miniforge3",
    ]
    # Dynamically scan sibling miniconda/conda toolchains next to workspace ancestor drives without hardcoding user paths
    cwd_ancestors = list(Path.cwd().resolve().parents) + list(Path(sys.executable).resolve().parents)
    for anc in cwd_ancestors[:4]:
        if anc.is_dir():
            try:
                for child in anc.iterdir():
                    if child.is_dir() and any(k in child.name.lower() for k in ("conda", "miniforge", "ffmpeg")):
                        conda_roots.append(child)
            except OSError:
                continue

    seen: set[Path] = set()
    for root in conda_roots:
        if not root or root in seen or not root.exists():
            continue
        seen.add(root)
        candidates.append(root / "Library" / "bin" / exe_name)
        candidates.append(root / "bin" / exe_name)
        envs_dir = root / "envs"
        if envs_dir.is_dir():
            try:
                for env_sub in envs_dir.iterdir():
                    candidates.append(env_sub / "Library" / "bin" / exe_name)
                    candidates.append(env_sub / "bin" / exe_name)
            except OSError:
                continue
    return candidates


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="VIDEOSEARCH_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    project_root: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[3])
    data_dir: Path = Field(default=Path("data"))
    database_url: Optional[str] = None

    vlm_api_key: Optional[str] = None
    vlm_base_url: str = "https://api.openai.com/v1"
    vlm_model: str = "gpt-4o-mini"

    youtube_api_key: Optional[str] = None
    douyin_api_base_url: Optional[str] = None
    tikhub_api_key: Optional[str] = None
    proxy_url: Optional[str] = None
    force_proxy_all: bool = False

    ffmpeg_bin: Optional[str] = None
    ffprobe_bin: Optional[str] = None
    ytdlp_bin: Optional[str] = None
    opencli_bin: Optional[str] = None

    @property
    def resolved_data_dir(self) -> Path:
        p = self.data_dir if self.data_dir.is_absolute() else (self.project_root / self.data_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def media_dir(self) -> Path:
        p = self.resolved_data_dir / "media"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def videos_dir(self) -> Path:
        p = self.media_dir / "videos"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def frames_dir(self) -> Path:
        p = self.media_dir / "frames"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def entities_dir(self) -> Path:
        p = self.media_dir / "entities"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def models_dir(self) -> Path:
        p = self.resolved_data_dir / "models"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def exports_dir(self) -> Path:
        p = self.project_root / "exports"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def web_dist_dir(self) -> Path:
        return self.project_root / "web" / "dist"

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        db_file = self.resolved_data_dir / "videosearch.db"
        return f"sqlite:///{db_file.as_posix()}"

    def get_ffmpeg(self) -> Optional[str]:
        if self.ffmpeg_bin:
            return self.ffmpeg_bin
        exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
        return _find_binary("ffmpeg", _default_ffmpeg_candidates(exe))

    def get_ffprobe(self) -> Optional[str]:
        if self.ffprobe_bin:
            return self.ffprobe_bin
        exe = "ffprobe.exe" if os.name == "nt" else "ffprobe"
        return _find_binary("ffprobe", _default_ffmpeg_candidates(exe))

    def get_ytdlp(self) -> Optional[str]:
        if self.ytdlp_bin:
            return self.ytdlp_bin
        home = Path.home()
        exe = "yt-dlp.exe" if os.name == "nt" else "yt-dlp"
        venv_candidate = Path(sys.executable).resolve().parent / exe
        if venv_candidate.is_file():
            return str(venv_candidate)
        return _find_binary(
            "yt-dlp",
            [
                home / ".agent-reach-venv" / "Scripts" / exe,
                home / ".agent-reach-venv" / "bin" / exe,
            ],
        )

    def get_opencli(self) -> Optional[str]:
        if self.opencli_bin:
            return self.opencli_bin
        home = Path.home()
        return _find_binary(
            "opencli",
            [
                home / "AppData" / "Roaming" / "npm" / "opencli.cmd",
                home / ".npm-global" / "bin" / "opencli",
            ],
        )

    def get_outbound_proxy(self, target_url_or_domain: Optional[str] = None) -> Optional[str]:
        """Resolve outbound HTTP proxy with automatic domestic CN direct split-tunneling."""
        if target_url_or_domain and not self.force_proxy_all:
            raw = target_url_or_domain.strip().lower()
            host = urlparse(raw).hostname.lower() if "://" in raw and urlparse(raw).hostname else raw
            if host and any(host == s or host.endswith("." + s) for s in _DOMESTIC_DIRECT_SUFFIXES):
                return None

        explicit = (
            self.proxy_url
            or os.environ.get("HTTPS_PROXY")
            or os.environ.get("HTTP_PROXY")
            or os.environ.get("ALL_PROXY")
        )
        if explicit:
            return explicit.strip()
        return _detect_windows_system_proxy()


settings = Settings()
