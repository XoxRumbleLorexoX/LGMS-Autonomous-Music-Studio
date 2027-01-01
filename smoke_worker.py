import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from scipy.io import wavfile

import jobs

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(HOME=tmp, LGMS_AUDIO_ROOT=tmp)
        wavfile.write(
            Path(tmp) / "source.wav",
            44100,
            (4000 * np.sin(2 * np.pi * 440 * np.arange(44100 * 4) / 44100)).astype(
                "int16"
            ),
        )
        try:
            subprocess.run(
                [sys.executable, str(Path(jobs.__file__).resolve()), "--background"],
                check=True,
            )
            assert jobs.worker_locked()
            job = jobs.enqueue_review("source.wav")["job"]
            for i in range(600):
                status = jobs.review_status(job)
                if status["state"] in ("complete", "failed", "interrupted"):
                    break
                time.sleep(0.2)
            print(status["state"], status["detail"])
            assert status["state"] == "complete"
            summary = jobs.queue_health()
            assert summary["worker_locked"] and summary["heartbeat"] == "recent", (
                summary
            )
            assert summary["counts"] == {"complete": 1}
            print("Live queue summary verified")
        finally:
            jobs.stop_reviews()
            for _ in range(100):
                if not jobs.worker_locked():
                    break
                time.sleep(0.1)
            assert not jobs.worker_locked()
            assert jobs.queue_health()["emergency_stop"]
            print("Detached worker stopped")
