"""Local playlist fixtures for the built-in live channels. No broadcaster requests."""
from dataclasses import replace
from io import BytesIO
from threading import Event, Thread
from unittest import TestCase
from unittest.mock import MagicMock, patch

from tv_demo.television.broadcasts import STATIONS
from tv_demo.television.live_stream import LiveStreams, stream_command
from tv_demo.television.quick_hls import SegmentFeed, StationBuffer


class Reply(BytesIO):
    status = 200
    length = 0


class FeedTests(TestCase):
    def setUp(self):
        with patch("http.client.HTTPSConnection") as connect:
            self.feed = SegmentFeed("https://tv.example/live/master.m3u8")
        self.http = connect.return_value
        self.http.sock = None

    def test_one_variant_two_initial_segments_then_only_new_segments(self):
        master = (b"#EXTM3U\n#EXT-X-STREAM-INF:RESOLUTION=640x360\nsmall.m3u8\n"
                  b"#EXT-X-STREAM-INF:RESOLUTION=1280x720\nhd/main.m3u8\n")
        first = b"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:11\n11.ts\n12.ts?t=2\n13.ts\n"
        second = b"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:12\n12.ts?t=2\n13.ts\n14.ts\n"
        self.http.getresponse.side_effect = map(Reply, [master, first, b"G12", b"G13",
                                                        second, b"G14"])
        pipe = MagicMock()
        output = bytearray()

        def partial_write(chunk):
            output.extend(chunk[:2])
            return len(chunk[:2])

        pipe.write.side_effect = partial_write
        with patch.object(self.feed.stopped, "wait", side_effect=[None, InterruptedError]):
            self.feed.run(pipe)
        self.assertEqual(output, b"G12G13G14")
        self.assertEqual([call.args[1] for call in self.http.request.call_args_list], [
            "/live/master.m3u8", "/live/hd/main.m3u8", "/live/hd/12.ts?t=2",
            "/live/hd/13.ts", "/live/hd/main.m3u8", "/live/hd/14.ts"])
        self.http.close.assert_called_once()

    def test_unsupported_sources_stop_before_retrieving_a_segment(self):
        for entry in (b"https://other.example/segment.ts", b"http://tv.example/s.ts",
                      b"#EXT-X-KEY:METHOD=AES-128\nseg.ts", b"#EXT-X-MAP:URI=init.mp4\nseg.ts",
                      b"#EXT-X-BYTERANGE:500\nseg.ts", b"seg.ts\n#EXT-X-ENDLIST"):
            with self.subTest(entry=entry):
                self.http.reset_mock()
                self.http.getresponse.return_value = Reply(b"#EXTM3U\n" + entry)
                pipe = MagicMock()
                self.feed.run(pipe)
                self.http.request.assert_called_once_with("GET", "/live/master.m3u8")
                pipe.write.assert_not_called()

    def test_cancel_stops_requests_and_only_builtins_get_the_fast_path(self):
        self.feed.cancel()
        self.feed.run(MagicMock())
        self.http.request.assert_not_called()
        direct = next(s for s in STATIONS if s.surfable)
        other = replace(direct, streams=("https://tv.example/new.m3u8",))
        self.assertEqual(LiveStreams("ffmpeg", [other]).fast_channels, [])
        self.assertEqual(LiveStreams(None, [direct]).fast_channels, [])
        args = stream_command("ffmpeg", direct.streams[0], "mp4", piped=True)
        self.assertEqual(args[args.index("-i")+1], "pipe:0")
        self.assertEqual(args[args.index("-protocol_whitelist")+1], "pipe")
        self.assertNotIn(direct.streams[0], args)


class WarmStreamTests(TestCase):
    def test_returning_viewers_share_two_latest_segments_and_live_edge(self):
        ready = Event()

        def chunks(feed):
            yield from (b"G1", None, b"G2", None, b"G3", None, b"G4-part")
            ready.set()
            feed.stopped.wait(5)

        station = StationBuffer("https://tv.example/live.m3u8")
        with patch.object(SegmentFeed, "chunks", chunks), patch("http.client.HTTPSConnection") as connect:
            self.addCleanup(station.stop)
            station.start()
            self.assertTrue(ready.wait(2))
            for _ in range(2):
                reader, pipe, received = station.reader(), MagicMock(), bytearray()

                def write(chunk):
                    received.extend(chunk)
                    if received.endswith(b"-part"):
                        reader.cancel()
                    return len(chunk)

                pipe.write.side_effect = write
                worker = Thread(target=reader.run, args=(pipe,), daemon=True)
                worker.start()
                worker.join(2)
                self.assertFalse(worker.is_alive())
                self.assertEqual(received, b"G2G3G4-part")
            connect.assert_called_once()
            station.stop()
            self.assertFalse(station._ready or station._partial)

    def test_warm_up_on_demand_and_release_after_last_viewer(self):
        streams = LiveStreams("ffmpeg", STATIONS)
        self.addCleanup(streams.reap, close=True)
        with patch.object(StationBuffer, "start", autospec=True) as start, \
                patch("subprocess.Popen") as spawn, \
                patch("tv_demo.television.live_stream.time") as clock:
            clock.monotonic.return_value = 0
            self.assertFalse(streams._buffers)
            with streams.connect("/live/gstv/0.fmp4", None):
                warmed = dict(streams._buffers)
                self.assertEqual(len(warmed), 5)
                self.assertIs(start.call_args_list[0].args[0], warmed["/live/gstv/0.fmp4"])
                spawn.assert_called_once()
            clock.monotonic.return_value = 19
            streams.reap()
            with streams.connect("/live/jiangning/0.fmp4", None):
                self.assertEqual(streams._buffers, warmed)
                self.assertEqual(start.call_count, 5)
            clock.monotonic.return_value = 20
            streams.reap()
            self.assertEqual(streams._buffers, warmed)
            clock.monotonic.return_value = 39
            streams.reap()
            self.assertFalse(streams._buffers)
            self.assertTrue(all(s._stopped.is_set() for s in warmed.values()))
            with streams.connect("/live/cctv4/0.fmp4", None):
                self.assertEqual(len(streams._buffers), 5)
                streams.reap(offline=True)
                self.assertFalse(streams._buffers)
