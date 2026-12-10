from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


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


settings = Settings()
