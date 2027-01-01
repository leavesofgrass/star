"""TTSBackend — abstract base class for all speech engines."""
import abc

from .._runtime import *  # noqa: F401,F403


class TTSBackend(abc.ABC):
    """Abstract base for all TTS engines.

    Subclasses **must** implement :meth:`available`, :meth:`speak`, and
    :meth:`stop`.  All other methods have safe no-op defaults; backends only
    override what they support.
    """

    #: Short identifier used in config and entry-points (e.g. ``"piper"``).
    #: Must match the key used in ``[project.entry-points."star.backends"]``.
    name: str = "base"

    #: Auto-selection order; lower = tried first.
    #: Built-ins use multiples of 10 (10, 20, …, 90).
    #: Third-party plugins should use values ≥ 100.
    priority: int = 50

    #: True when :meth:`speak` calls ``on_word(offset, length)`` for each
    #: spoken word, with *offset* relative to the text passed in.  The manager
    #: hands ``on_word`` only to backends that declare it; every other backend
    #: is paced by the highlight timer alone.
    emits_word_events: bool = False

    #: True when those word events fire as each word is heard (paced to the
    #: audio), rather than early or in bursts.  The highlight timer then keeps
    #: its estimate within one word of the last event instead of four.
    word_events_paced: bool = False

    #: True when star plays this engine's audio through an ``AudioSink`` and can count samples.
    audio_clock: bool = False

    #: True when a rate change takes effect inside the utterance being spoken.
    live_rate: bool = False

    #: True when :meth:`pause` and :meth:`resume` hold and continue the speech in place.
    can_pause: bool = False

    #: True when star can add silence to this engine's audio; else it delays the next utterance.
    silence: bool = False

    #: What went wrong, in a few words.  An engine that fails after
    #: :meth:`speak` has returned sets it and then calls ``on_done``.
    last_error: str = ""

    @abc.abstractmethod
    def available(self) -> bool:
        return False

    @abc.abstractmethod
    def speak(
        self,
        text: str,
        on_word: Optional[Callable[[int, int], None]] = None,
        on_done: Optional[Callable[[], None]] = None,
    ) -> None:
        if on_done:
            on_done()

    @abc.abstractmethod
    def stop(self) -> None:
        pass

    def pause(self) -> None:
        """Pause in place.  Called only when :attr:`can_pause` is True."""

    def resume(self) -> None:
        """Go on from where :meth:`pause` stopped."""

    def effective_wpm(self) -> Optional[float]:
        """Return the real words per minute at the current voice and rate.

        None when the engine does not know.  The speech service then measures
        it, if :meth:`export_to_wav` works, or uses the rate that was set.
        """
        return None

    def set_rate(self, wpm: int) -> None:
        pass

    def set_volume(self, vol: float) -> None:
        pass

    def set_voice(self, voice_id: str) -> None:
        pass

    def list_voices(self) -> List[Dict[str, str]]:
        return []

    def export_to_wav(self, text: str, wav_path: str) -> None:
        """Synthesize *text* and write the result to *wav_path* (WAV format).

        This call is **blocking**.  Raises ``RuntimeError`` if the backend
        does not support audio file export or is unavailable.
        """
        raise RuntimeError(f"Backend '{self.name}' does not support audio file export.")

    @property
    def speaking(self) -> bool:
        return False
