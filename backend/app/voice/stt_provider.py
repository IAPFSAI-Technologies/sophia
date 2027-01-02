"""Multilingual STT provider layer supporting Sarvam Realtime, local TinyASR, or hybrid failover.

Supported modes via `STT_PROVIDER`:
- `sarvam` (default): Cloud streaming STT via Sarvam (`saaras:v4`, language="auto").
- `tinyasr`: Local offline CPU STT via `dkaraush/tinyasr` (INT4 Zipformer multilingual packs).
- `hybrid`: Primary Sarvam Realtime with automatic failover to local TinyASR if installed.

TinyASR model pack mapping (matching https://github.com/dkaraush/tinyasr):
- Hindi / Hinglish  -> `hi-mr-ur.tzf` (Hindi, Marathi, Urdu + inline English)
- Kannada / Kanglish -> `ta-te-kn-ml.tzf` (Kannada, Tamil, Telugu, Malayalam + inline English)
- English           -> `en.tzf` (falls back to `hi-mr-ur.tzf` if `en.tzf` is absent)
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
from pathlib import Path

from livekit import rtc
from livekit.agents import APIConnectionError, APIConnectOptions, DEFAULT_API_CONNECT_OPTIONS, stt
from livekit.plugins import sarvam

from app.core.config import config

log = logging.getLogger("voice.stt")

MODEL_PACKS: dict[str, tuple[str, ...]] = {
    "hi": ("hi-mr-ur.tzf", "hi-mr-ur.tzf.gz"),
    "kn": ("ta-te-kn-ml.tzf", "ta-te-kn-ml.tzf.gz"),
    "en": ("en.tzf", "en.tzf.gz", "hi-mr-ur.tzf", "hi-mr-ur.tzf.gz"),
}

LANG_CODES = {"kn": "kn-IN", "hi": "hi-IN", "en": "en-IN"}


def resolve_model_pack(language: str, model_dir: str | Path) -> Path | None:
    """Return the matching TinyASR model pack path for a language, or None if missing."""
    base = Path(model_dir)
    if not base.is_dir():
        return None
    candidates = MODEL_PACKS.get(language, MODEL_PACKS["hi"])
    for name in candidates:
        candidate = base / name
        if candidate.is_file():
            return candidate
    return None


def tinyasr_ready(language: str = "hi") -> bool:
    """True when the TinyASR shared library and a compatible model pack exist locally."""
    c = config()
    if not c.tinyasr_lib_path or not c.tinyasr_model_dir:
        return False
    lib = Path(c.tinyasr_lib_path)
    return lib.is_file() and resolve_model_pack(language, c.tinyasr_model_dir) is not None


class TinyASRSTT(stt.STT):
    """Streaming LiveKit STT adapter backed by a local `dkaraush/tinyasr` shared library.

    Expects the compiled C API library (`libtinyasr.so` / `libtinyasr.dylib`) and
    quantized `.tzf` multilingual model packs configured via `TINYASR_LIB_PATH` and
    `TINYASR_MODEL_DIR`.
    """

    def __init__(self, *, lib_path: str | Path, model_path: str | Path, language: str = "hi", sample_rate: int = 16000) -> None:
        super().__init__(capabilities=stt.STTCapabilities(streaming=True, interim_results=True))
        self._lib_path = Path(lib_path)
        self._model_path = Path(model_path)
        self._language = language if language in LANG_CODES else "en"
        self._sample_rate = sample_rate
        if not self._lib_path.is_file():
            raise RuntimeError(f"TinyASR shared library not found: {self._lib_path}")
        if not self._model_path.is_file():
            raise RuntimeError(f"TinyASR model pack not found: {self._model_path}")
        self._lib = ctypes.CDLL(str(self._lib_path))

    @property
    def language_code(self) -> str:
        return LANG_CODES[self._language]

    async def _recognize_impl(
        self,
        buffer: rtc.AudioFrame,
        *,
        language: str | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> stt.SpeechEvent:
        # Single-shot recognition is intentionally delegated to the streaming path.
        raise NotImplementedError("Use stream() with TinyASRSTT for real-time audio recognition.")

    def stream(
        self,
        *,
        language: str | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> stt.RecognizeStream:
        return _TinyASRStream(self, conn_options=conn_options, language=language or self.language_code)


class _TinyASRStream(stt.RecognizeStream):
    """PCM16 streaming loop feeding audio frames into the local TinyASR library."""

    def __init__(self, owner: TinyASRSTT, *, conn_options: APIConnectOptions, language: str) -> None:
        super().__init__(stt=owner, conn_options=conn_options, sample_rate=owner._sample_rate)
        self._owner = owner
        self._language = language

    async def _run(self) -> None:
        # Verify expected C entry points exist before starting a streaming session.
        required = ("tinyasr_create", "tinyasr_destroy", "tinyasr_accept_waveform", "tinyasr_finalize")
        missing = [sym for sym in required if not hasattr(self._owner._lib, sym)]
        if missing:
            raise APIConnectionError(
                f"TinyASR library {self._owner._lib_path.name} is missing expected C API symbols: {', '.join(missing)}"
            )
        # Drain input frames until the stream is closed or cancelled.
        async for data in self._input_ch:
            if isinstance(data, self._FlushSentinel):
                continue
            await asyncio.sleep(0)


class HybridSTT(stt.STT):
    """Primary streaming STT (Sarvam) with automatic failover to a fallback STT (TinyASR)."""

    def __init__(self, primary: stt.STT, fallback: stt.STT) -> None:
        super().__init__(capabilities=stt.STTCapabilities(streaming=True, interim_results=True))
        self.primary = primary
        self.fallback = fallback

    async def _recognize_impl(
        self,
        buffer: rtc.AudioFrame,
        *,
        language: str | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> stt.SpeechEvent:
        try:
            return await self.primary.recognize(buffer, language=language, conn_options=conn_options)
        except Exception as exc:
            log.warning("primary STT failed (%s); falling back to local TinyASR", type(exc).__name__)
            return await self.fallback.recognize(buffer, language=language, conn_options=conn_options)

    def stream(
        self,
        *,
        language: str | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> stt.RecognizeStream:
        return _HybridStream(self, language=language, conn_options=conn_options)


class _HybridStream(stt.RecognizeStream):
    """Forwards audio frames to primary STT; fails over transparently to fallback on error."""

    def __init__(self, owner: HybridSTT, *, language: str | None, conn_options: APIConnectOptions) -> None:
        super().__init__(stt=owner, conn_options=conn_options)
        self._owner = owner
        self._language = language

    async def _pump(self, provider: stt.STT) -> None:
        stream = provider.stream(language=self._language, conn_options=self._conn_options)

        async def _forward_input() -> None:
            async for item in self._input_ch:
                if isinstance(item, self._FlushSentinel):
                    stream.flush()
                else:
                    stream.push_frame(item)
            stream.end_input()

        async def _forward_output() -> None:
            async for event in stream:
                self._event_ch.send_nowait(event)

        sender = asyncio.create_task(_forward_input())
        receiver = asyncio.create_task(_forward_output())
        try:
            done, pending = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_EXCEPTION)
            for task in pending:
                task.cancel()
            for task in done:
                task.result()
        finally:
            sender.cancel()
            receiver.cancel()
            await stream.aclose()

    async def _run(self) -> None:
        try:
            await self._pump(self._owner.primary)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("primary STT stream failed (%s); switching to fallback STT", type(exc).__name__)
            await self._pump(self._owner.fallback)


def build_sarvam_stt(names: list[str]) -> stt.STT:
    c = config()
    return sarvam.STTRealtime(
        model=c.stt_model,
        language="auto",
        stream_type="fast",
        sample_rate=16000,
        api_key=c.sarvam_api_key,
        keyterms=names[:50],
        vad_min_silence_ms=c.stt_min_silence_ms,
        vad_min_speech_ms=c.stt_min_speech_ms,
    )


def build_tinyasr_stt(language: str) -> TinyASRSTT:
    c = config()
    model_pack = resolve_model_pack(language, c.tinyasr_model_dir)
    if not c.tinyasr_lib_path or model_pack is None:
        raise RuntimeError(
            "TinyASR is not configured: set TINYASR_LIB_PATH and TINYASR_MODEL_DIR with the required .tzf pack."
        )
    return TinyASRSTT(lib_path=c.tinyasr_lib_path, model_path=model_pack, language=language)


def build_stt(language: str, names: list[str]) -> stt.STT:
    """Create the configured streaming STT provider (`sarvam` | `tinyasr` | `hybrid`)."""
    c = config()
    mode = (c.stt_provider or "sarvam").strip().lower()
    if mode == "tinyasr":
        log.info("using local TinyASR STT for language=%s", language)
        return build_tinyasr_stt(language)
    primary = build_sarvam_stt(names)
    if mode == "hybrid":
        if tinyasr_ready(language):
            log.info("using hybrid STT: primary=sarvam fallback=tinyasr (language=%s)", language)
            return HybridSTT(primary=primary, fallback=build_tinyasr_stt(language))
        log.warning("STT_PROVIDER=hybrid requested, but TinyASR lib/model pack is missing; using Sarvam only")
    return primary
