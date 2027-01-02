from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent.parent


class Config(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_url: str = f"sqlite:///{ROOT / 'data' / 'demo.db'}"
    data_key: str = ""  # Fernet key: phones, transcripts and recordings are encrypted with it
    initial_admin_setup_token: SecretStr | None = None  # temporary setup-only secret; never an administrator credential
    recordings_dir: Path = ROOT / "data" / "recordings"
    secure_cookies: bool = False  # true behind HTTPS
    corporation: str = "Bengaluru West City Corporation"

    demo_mode: bool = True  # says "demo" in the greeting and only dials consented numbers
    consented_numbers: str = ""  # comma separated; the only phones a demo may ring
    dialer: str = "simulate"  # simulate | livekit

    livekit_url: str = ""
    livekit_public_url: str = ""  # what the browser connects to, if different
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    sip_trunk_id: str = ""
    sip_caller_id: str = ""

    sarvam_api_key: str = ""
    stt_provider: str = "sarvam"  # sarvam | tinyasr | hybrid (sarvam with local tinyasr fallback)
    stt_model: str = "saaras:v4"
    tinyasr_lib_path: str = ""  # path to libtinyasr.so / libtinyasr.dylib for local offline STT
    tinyasr_model_dir: str = ""  # directory containing hi-mr-ur.tzf, ta-te-kn-ml.tzf, en.tzf
    tts_model: str = "bulbul:v4-flash"
    voice_kn: str = "chaitra_kn_conversation"
    voice_hi: str = "chaitra_hi_customer"
    voice_en: str = "neha_en_customer"
    speech_pace: float = 1.0

    # Turn-taking. Starting values, to be tuned on real calls; seconds unless the name says ms.
    vad_threshold_browser: float = 0.55  # how sure Silero must be that a frame is speech
    vad_threshold_phone: float = 0.6  # phone lines are noisier
    vad_min_speech: float = 0.05  # shorter sounds are not speech at all
    vad_min_silence: float = 0.35  # silence that ends one stretch of speech
    endpoint_min_delay: float = 1.0  # silence before a finished sentence is answered; people pause this long between sentences
    endpoint_max_delay: float = 2.5  # the same, when the words stop mid-thought ("I will pay...")
    smart_turn: bool = True  # also judge by tone whether a Hindi or English speaker has finished
    smart_turn_threshold: float = 0.7  # higher: more patient
    interrupt_after_browser: float = 0.25  # speech over the agent this long stops it
    interrupt_after_phone: float = 0.35  # longer: speakerphone echo comes in short bursts
    resume_after: float = 1.5  # stopped for a noise and no words came: carry on after this
    aec_warmup_browser: float = 1.0  # while echo cancellation settles at the very start, the agent cannot be interrupted
    aec_warmup_phone: float = 3.0  # ours first has to find the delay of the line
    phone_echo_cancellation: bool = True  # WebRTC AEC3 in this process; browsers run their own
    stt_min_speech_ms: int = 120
    stt_min_silence_ms: int = 600  # shorter pauses do not split what the recogniser hears; keep it under endpoint_min_delay
    reconnect_grace: float = 10.0  # a browser that lost the network may come back this long

    llm_provider: str = "sarvam"  # sarvam | bedrock | openai_compatible | none
    llm_model: str = "sarvam-105b-conversations"
    llm_base_url: str = ""
    llm_api_key: str = ""
    aws_region: str = "ap-south-1"

    @property
    def consented(self) -> set[str]:
        from app.core.security import normalise_phone
        return {p for n in self.consented_numbers.split(",") if (p := normalise_phone(n))}

    @property
    def voice_ready(self) -> bool:
        return bool(self.livekit_url and self.livekit_api_key and self.livekit_api_secret and self.sarvam_api_key)

    @property
    def phone_ready(self) -> bool:
        return self.voice_ready and bool(self.sip_trunk_id and self.sip_caller_id)


@lru_cache
def config() -> Config:
    return Config()


# Campaign rules an administrator can change on screen. A campaign copies them when created.
DEFAULT_SETTINGS = {
    "max_attempts": 3,
    "window_start": "10:00",
    "window_end": "19:00",
    "call_on_sundays": False,
    "holidays": ["2027-01-15", "2027-01-26"],
    "retry_gap_days": 1,
    "reminder_days_before": 1,
    "reminder_days_after": 2,
    "reminder_attempts": 1,
    "calls_at_once": 2,
    "ring_seconds": 35,
    "max_call_seconds": 300,
    "retention_days": 180,
    # Rupees. Sarvam pay-as-you-go list prices, checked 23 Dec 2026, before GST. Telephony is an assumption until a provider quotes.
    "rate_phone_per_min": 1.0,
    "rate_stt_per_min": 0.49,
    "rate_tts_per_1000_chars": 2.0,
    "rate_llm_in_per_million": 10.0,
    "rate_llm_out_per_million": 25.0,
}
