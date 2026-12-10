from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _find_binary(name: str, extra_candidates: list[Path]) -> Optional[str]:
    """Locate an executable on PATH or in common local tool environments."""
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
        home / "miniconda3" / "Library" / "bin" / exe_name,
    ]
    # Scan sibling conda envs if CONDA_PREFIX or standard Windows conda roots exist
    conda_roots = [
        Path(os.environ.get("CONDA_PREFIX", "")) if os.environ.get("CONDA_PREFIX") else None,
        Path(os.environ.get("MAMBA_ROOT_PREFIX", "")) if os.environ.get("MAMBA_ROOT_PREFIX") else None,
        home / "anaconda3",
        home / "miniconda3",
    ]
    for root in conda_roots:
        if root and root.exists():
            direct = root / "Library" / "bin" / exe_name
            candidates.append(direct)
            envs_dir = root / "envs"
            if envs_dir.is_dir():
                for env_sub in envs_dir.iterdir():
                    candidates.append(env_sub / "Library" / "bin" / exe_name)
    return candidates


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="VIDEOSEARCH_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    project_root: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[2])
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
            ],
        )


settings = Settings()
