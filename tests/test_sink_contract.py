"""The audio sink contract, on the sink that plays nothing."""
import pytest

from star.tts.sink import AudioSink, FakeSink


def _samples(count):
    return bytes(2 * count)


def test_counts_after_push_and_advance():
    sink = FakeSink()
    assert isinstance(sink, AudioSink)
    assert sink.sample_rate == 22050
    assert (sink.pushed, sink.consumed) == (0, 0)
    sink.push(_samples(100))
    assert (sink.pushed, sink.consumed) == (100, 0)
    assert sink.advance(30) == 30
    assert (sink.pushed, sink.consumed) == (100, 30)
    assert sink.advance(500) == 70  # no more than is queued
    assert (sink.pushed, sink.consumed) == (100, 100)
    sink.push(_samples(5))
    assert (sink.pushed, sink.consumed) == (105, 100)


def test_a_paused_sink_consumes_nothing():
    sink = FakeSink(16000)
    assert sink.sample_rate == 16000
    sink.push(_samples(10))
    sink.pause()
    assert sink.advance(10) == 0
    sink.push(_samples(10))
    assert (sink.pushed, sink.consumed) == (20, 0)
    sink.resume()
    assert sink.advance(15) == 15
    assert (sink.pushed, sink.consumed) == (20, 15)


def test_clear_drops_the_queue_and_the_counts():
    sink = FakeSink()
    sink.push(_samples(10))
    sink.advance(4)
    sink.clear()
    assert (sink.pushed, sink.consumed) == (0, 0)
    assert sink.advance(10) == 0


def test_half_a_sample_is_refused():
    with pytest.raises(ValueError):
        FakeSink().push(b"abc")
