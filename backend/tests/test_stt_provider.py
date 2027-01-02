from __future__ import annotations

from pathlib import Path

import pytest

from app.voice.stt_provider import MODEL_PACKS, resolve_model_pack


def test_resolve_model_pack_matches_hindi_and_kannada(tmp_path: Path) -> None:
    hi = tmp_path / "hi-mr-ur.tzf"
    kn = tmp_path / "ta-te-kn-ml.tzf"
    hi.write_bytes(b"hi")
    kn.write_bytes(b"kn")

    assert resolve_model_pack("hi", tmp_path) == hi
    assert resolve_model_pack("kn", tmp_path) == kn
    # English falls back to the Indic pack when en.tzf is absent
    assert resolve_model_pack("en", tmp_path) == hi


def test_resolve_model_pack_prefers_en_pack_when_present(tmp_path: Path) -> None:
    hi = tmp_path / "hi-mr-ur.tzf"
    en = tmp_path / "en.tzf"
    hi.write_bytes(b"hi")
    en.write_bytes(b"en")

    assert resolve_model_pack("en", tmp_path) == en
    assert resolve_model_pack("hi", tmp_path) == hi


def test_resolve_model_pack_returns_none_when_missing(tmp_path: Path) -> None:
    assert resolve_model_pack("kn", tmp_path) is None
    assert resolve_model_pack("hi", tmp_path / "does-not-exist") is None
    assert "hi-mr-ur.tzf" in MODEL_PACKS["hi"]
    assert "ta-te-kn-ml.tzf" in MODEL_PACKS["kn"]


@pytest.mark.parametrize("lang", ["hi", "kn", "en"])
def test_build_stt_tinyasr_without_files_raises(monkeypatch, lang: str) -> None:
    from app.core import config as cfg_mod
    from app.voice import stt_provider

    c = cfg_mod.Config(stt_provider="tinyasr", tinyasr_lib_path="", tinyasr_model_dir="")
    monkeypatch.setattr(stt_provider, "config", lambda: c)

    with pytest.raises(RuntimeError, match="TinyASR is not configured"):
        stt_provider.build_stt(lang, ["Sophia"])
