"""Does the voice sound finished? Pipecat's Smart Turn v3.2, run on the CPU inside the worker.

It listens to tone and pace, so it hears that "main agle somvaar ko" goes on, which silence alone cannot tell.
Model: https://huggingface.co/pipecat-ai/smart-turn-v3 (BSD 2-clause, see LICENSE). It knows Hindi and
English but not Kannada: Kannada always sounds unfinished to it, so it must not be asked.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import onnxruntime

RATE, SECONDS = 16000, 8
LANGUAGES = {"hi", "en"}
_FFT, _HOP, _MELS = 400, 160, 80


def _mel_filters() -> np.ndarray:
    """The mel filter bank Whisper uses (Slaney scale and norm)."""
    linear, log_from, step = 200 / 3, 1000.0, np.log(6.4) / 27
    top = log_from / linear + np.log(RATE / 2 / log_from) / step
    mels = np.linspace(0, top, _MELS + 2)
    knee = log_from / linear
    hz = np.where(mels < knee, mels * linear, log_from * np.exp(step * (mels - knee)))
    bins = np.linspace(0, RATE / 2, _FFT // 2 + 1)
    rise = (bins[None, :] - hz[:-2, None]) / np.diff(hz)[:-1, None]
    fall = (hz[2:, None] - bins[None, :]) / np.diff(hz)[1:, None]
    return np.maximum(0, np.minimum(rise, fall)) * (2 / (hz[2:] - hz[:-2]))[:, None]


_FILTERS = _mel_filters()
_WINDOW = np.hanning(_FFT + 1)[:-1]


def features(sound: np.ndarray) -> np.ndarray:
    """Whisper's log-mel picture of the last 8 seconds, with silence put in front of shorter sound."""
    x = sound[-RATE * SECONDS:].astype(np.float64) / 32768
    x = np.pad(x, (RATE * SECONDS - len(x), 0))
    x = (x - x.mean()) / np.sqrt(x.var() + 1e-7)
    x = np.pad(x, _FFT // 2, mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(x, _FFT)[::_HOP][:-1]
    power = np.abs(np.fft.rfft(frames * _WINDOW, axis=1)) ** 2
    mel = np.log10(np.maximum(power @ _FILTERS.T, 1e-10)).T
    return ((np.maximum(mel, mel.max() - 8) + 4) / 4).astype(np.float32)


class SmartTurn:
    def __init__(self) -> None:
        options = onnxruntime.SessionOptions()
        options.inter_op_num_threads = options.intra_op_num_threads = 1  # leave the other core to the call
        self._model = onnxruntime.InferenceSession(str(Path(__file__).with_name("smart-turn-v3.2-cpu.onnx")), options, providers=["CPUExecutionProvider"])

    def finished(self, sound: np.ndarray) -> float:
        """How likely it is, 0 to 1, that the speaker is done. sound: one turn, 16 kHz mono int16."""
        return float(self._model.run(None, {"input_features": features(sound)[None]})[0].ravel()[0])
