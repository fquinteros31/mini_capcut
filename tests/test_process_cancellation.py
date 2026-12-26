import io
import sys
import time
import traceback
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch

from mi_video_studio import ai_runtime, matte
from mi_video_studio.media import Cancelled, MediaError, capture, kill_process, log_tail, owned_process, popen, progress_updates


class ProcessCancellationTests(unittest.TestCase):
    def test_short_capture_times_out_and_log_reads_are_bounded(self):
        with self.assertRaisesRegex(MediaError, "tiempo de espera"):
            capture([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.1)
        updates = io.BytesIO(b"first\nsecond\nthird")
        self.assertEqual(progress_updates(updates, 9), [b"first"])
        self.assertEqual(progress_updates(updates, 9), [b"second"])
        self.assertEqual(updates.read(), b"third")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "error.log"
            path.write_bytes(b"x" * 10000 + b"tail")
            self.assertEqual(log_tail(path, 4), b"tail")

    def test_matte_cancel_releases_decoder_read_and_stops_both_processes(self):
        session = SimpleNamespace(get_inputs=lambda: (SimpleNamespace(name="frame"),))
        simulator = SimpleNamespace(SessionOptions=SimpleNamespace, InferenceSession=lambda *_args, **_opts: session)
        cancel, spawned = Event(), Event()
        processes, errors = [], []

        def fake_ffmpeg(_args, **options):
            process = popen([sys.executable, "-c", "import time; time.sleep(8)"], **options)
            processes.append(process)
            if len(processes) == 2:
                spawned.set()
            return process

        with TemporaryDirectory() as folder, patch.dict(sys.modules, {
            "numpy": SimpleNamespace(), "onnxruntime": simulator, "PIL": SimpleNamespace(Image=None),
        }), patch.object(matte, "popen", fake_ffmpeg):
            root = Path(folder)
            request = dict(model="fixture", width=16, height=16, fps=30, duration=1, ffmpeg="fixture",
                           path="fixture", video_index=0, quality=28, output=root / "output.webm")

            def run():
                try:
                    matte.process(request, root, cancel, lambda _: None)
                except Exception as error:
                    errors.append(error)

            worker = Thread(target=run)
            worker.start()
            try:
                self.assertTrue(spawned.wait(3), errors)
                cancel.set()
                worker.join(3)
                self.assertFalse(worker.is_alive())
                self.assertEqual(len(errors), 1)
                self.assertIsInstance(errors[0], Cancelled)
                self.assertTrue(all(process.poll() is not None for process in processes))
            finally:
                cancel.set()
                for process in processes:
                    kill_process(process)
                worker.join(4)

    def test_ai_timeout_after_cancel_stops_the_workers_descendant(self):
        child = ("import sys,time; from pathlib import Path; path=Path(sys.argv[1]); "
                 "deadline=time.monotonic()+8\nwhile time.monotonic()<deadline:\n"
                 "    with path.open('ab') as marker: marker.write(b'x')\n    time.sleep(0.025)\n")
        script = ("import subprocess,sys,time\nfrom pathlib import Path\n"
                  "while not (Path(sys.argv[1])/'ready').exists(): time.sleep(0.02)\n"
                  f"subprocess.Popen([sys.executable, '-c', {child!r}, sys.argv[2]])\n"
                  "time.sleep(8)\n")
        cancel = Event()
        parents, errors = [], []
        with TemporaryDirectory() as folder:
            heartbeat = Path(folder) / "child.log"

            @contextmanager
            def launch(args, **options):
                with owned_process([sys.executable, "-c", script, args[-1], heartbeat], **options) as process:
                    parents.append(process)
                    yield process

            def run():
                try:
                    ai_runtime._run({"operation": "fixture"}, cancel, lambda _: None)
                except Exception as error:
                    errors.append((error, traceback.format_exc()))

            with patch.object(ai_runtime, "owned_process", launch), patch.object(ai_runtime, "ai_available", return_value=True), \
                 patch.object(ai_runtime, "packaged_worker", return_value=Path(sys.executable)), \
                 patch.object(ai_runtime, "AI_CANCEL_GRACE", 0.2):
                worker = Thread(target=run)
                worker.start()
                try:
                    deadline = time.monotonic() + 5
                    while not heartbeat.exists() and worker.is_alive() and time.monotonic() < deadline:
                        time.sleep(0.025)
                    self.assertTrue(heartbeat.exists(), errors)
                    cancel.set()
                    worker.join(4)
                    self.assertFalse(worker.is_alive())
                    self.assertEqual(len(errors), 1)
                    self.assertIsNotNone(parents[0].poll())
                    size = heartbeat.stat().st_size
                    time.sleep(0.2)
                    self.assertEqual(heartbeat.stat().st_size, size)
                    self.assertIsInstance(errors[0][0], Cancelled, errors[0][1])
                finally:
                    cancel.set()
                    worker.join(5)
