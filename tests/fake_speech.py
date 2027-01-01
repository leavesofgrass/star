"""A stand-in for the speech service, for tests of the user interfaces."""
from star.tts.status import Status


class FakeSpeech:
    """Notes what an interface asks the speech service for.  Nothing speaks."""

    def __init__(self):
        #: What was asked, oldest first: ("read", start), ("pause",) and so on.
        self.calls = []
        self._readings = 0
        self._news = []

    def asked(self, command):
        """Return the calls of *command*."""
        return [call for call in self.calls if call[0] == command]

    def tell(self, kind, message=""):
        """Have news of the last reading for the interface to take."""
        self._news.append(Status(kind, self._readings, message))

    def read(self, text, start=0, blocks=()):
        self.calls.append(("read", start))
        self._readings += 1
        return self._readings

    def say(self, text):
        self.calls.append(("say", text))
        self._readings += 1
        return self._readings

    def stop(self):
        self.calls.append(("stop",))

    def pause(self):
        self.calls.append(("pause",))

    def resume(self):
        self.calls.append(("resume",))

    def resume_at(self, src_pos):
        self.calls.append(("resume_at", src_pos))

    def set_rate(self, wpm):
        self.calls.append(("set_rate", wpm))

    def news(self):
        news, self._news = self._news, []
        return news

    def close(self):
        self.calls.append(("close",))
