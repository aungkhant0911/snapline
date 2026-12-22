"""Screen + optional system-sound capture, H.264/AAC output and trimmed export."""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QThread, QTimer, Signal

from .config import ensure_data_dirs
from .utils import clamp

CREATE_NO_WINDOW = 0x08000000
AUDIO_RATE = 48000
AUDIO_CHANNELS = 2


def ffmpeg_executable() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def probe_has_audio(path: str | Path) -> bool | None:
    """Inspect an MP4 with FFmpeg and report whether it actually has an audio stream."""
    try:
        res = subprocess.run(
            [ffmpeg_executable(), "-hide_banner", "-i", str(path)],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=12,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        text = res.stderr.decode("utf-8", errors="ignore")
        return bool(re.search(r"Stream #\d+:\d+.*Audio:", text))
    except Exception:
        return None


def system_audio_available() -> bool:
    """True when Windows exposes a default playback endpoint we can loop back."""
    try:
        import soundcard as sc

        return sc.default_speaker() is not None
    except Exception:
        return False


class LoopbackAudioRecorder:
    """Records the default playback device (what the main screen plays) to WAV."""

    def __init__(self, wav_path: Path):
        self.wav_path = Path(wav_path)
        self.error: str | None = None
        self.started_at: float | None = None
        self.lead_offset = 0.0
        self.frames = 0
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self):
        self._thread = threading.Thread(target=self._run, name="SnaplineAudio", daemon=True)
        self._thread.start()

    def wait_ready(self, timeout: float = 1.8) -> bool:
        return self._ready.wait(timeout)

    def stop(self):
        self._stop.set()

    def join(self, timeout: float = 2.5):
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self):
        try:
            import warnings
            import wave

            import numpy as np

            with warnings.catch_warnings():
                import soundcard as sc

                warnings.filterwarnings("ignore", message="data discontinuity in recording")
                speaker = sc.default_speaker()
                if speaker is None:
                    raise RuntimeError("No playback device is available.")
                try:
                    mic = sc.get_microphone(id=str(speaker.id), include_loopback=True)
                except Exception:
                    mic = None
                if mic is None or not getattr(mic, "isloopback", False):
                    loops = [m for m in sc.all_microphones(include_loopback=True) if getattr(m, "isloopback", False)]
                    if not loops:
                        raise RuntimeError("No system-sound loopback device was found.")
                    mic = next((m for m in loops if m.name == speaker.name), loops[0])

                self.wav_path.parent.mkdir(parents=True, exist_ok=True)
                with wave.open(str(self.wav_path), "wb") as wf:
                    wf.setnchannels(AUDIO_CHANNELS)
                    wf.setsampwidth(2)
                    wf.setframerate(AUDIO_RATE)
                    with mic.recorder(samplerate=AUDIO_RATE, channels=AUDIO_CHANNELS, blocksize=2048) as rec:
                        self.started_at = time.perf_counter()
                        self._ready.set()
                        while not self._stop.is_set():
                            data = rec.record(numframes=2048)
                            if data is None or len(data) == 0:
                                continue
                            if getattr(data, "ndim", 1) == 1:
                                data = np.column_stack([data, data])
                            pcm = (np.clip(data, -1.0, 1.0) * 32767.0).astype("<i2")
                            wf.writeframes(pcm.tobytes())
                            self.frames += int(len(pcm))
        except Exception as exc:
            self.error = str(exc) or exc.__class__.__name__
        finally:
            self._ready.set()


def _mux_audio(video_path: Path, wav_path: Path, duration: float, lead: float, audio_frames: int) -> tuple[bool, str]:
    """Combine captured video with loopback WAV, aligned to the first video frame."""
    wav_duration = audio_frames / float(AUDIO_RATE) if audio_frames > 0 else 0.0
    lead = max(0.0, min(float(lead), max(0.0, wav_duration - 0.04)))
    mux_path = video_path.with_name(video_path.stem + ".mux.mp4")
    try:
        cmd = [ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(video_path)]
        if lead > 0.005:
            cmd += ["-ss", f"{lead:.5f}"]
        cmd += [
            "-i", str(wav_path),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
            "-af", "apad", "-t", f"{max(0.02, duration):.5f}",
            "-movflags", "+faststart", str(mux_path),
        ]
        res = subprocess.run(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            timeout=35, creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if res.returncode == 0 and mux_path.exists() and mux_path.stat().st_size > 0:
            os.replace(mux_path, video_path)
            return True, ""
        detail = res.stderr.decode("utf-8", errors="ignore").strip()[-300:]
        try:
            mux_path.unlink(missing_ok=True)
        except Exception:
            pass
        return False, detail or f"FFmpeg audio mux failed ({res.returncode})."
    except Exception as exc:
        try:
            mux_path.unlink(missing_ok=True)
        except Exception:
            pass
        return False, str(exc)


class _CaptureThread(QThread):
    elapsed = Signal(float)
    done = Signal(str, dict)
    failed = Signal(str)

    def __init__(self, region: dict, fps: int, output_path: Path, audio: LoopbackAudioRecorder | None = None, parent=None):
        super().__init__(parent)
        self.region = dict(region)
        self.fps = int(fps)
        self.output_path = Path(output_path)
        self.audio = audio
        self._stop = threading.Event()

    def request_stop(self) -> None:
        self._stop.set()
        if self.audio is not None:
            self.audio.stop()

    def run(self) -> None:
        import mss

        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        log_path = self.output_path.with_suffix(".log")
        log_file, proc, sct = None, None, None
        frames = 0
        width = int(self.region.get("width", 0))
        height = int(self.region.get("height", 0))
        fps = max(1, self.fps)
        try:
            if width < 2 or height < 2:
                self.failed.emit("The selected area is too small to record.")
                return
            cmd = [
                ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-y",
                "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{width}x{height}", "-framerate", str(fps), "-i", "-",
                "-an", "-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(self.output_path),
            ]
            log_file = open(log_path, "wb")
            proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_file,
                bufsize=0, creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            try:
                sct = mss.mss(with_cursor=True)
            except Exception:
                sct = mss.mss()
                try:
                    sct.with_cursor = True
                except Exception:
                    pass
            try:
                sct.grab(self.region)  # warm up GDI before timing the first frame
            except Exception:
                pass

            # Align the loopback audio with the first frame we actually record.
            if self.audio is not None and self.audio.started_at is not None:
                self.audio.lead_offset = max(0.0, time.perf_counter() - self.audio.started_at)

            interval = 1.0 / fps
            next_frame = time.perf_counter()
            last_emit = 0.0
            self.elapsed.emit(0.0)
            while not self._stop.is_set():
                now = time.perf_counter()
                wait = next_frame - now
                if wait > 0.0005:
                    if self._stop.wait(min(wait, 0.02)):
                        break
                    continue
                if self._stop.is_set():
                    break
                try:
                    data = sct.grab(self.region).bgra
                except Exception as exc:
                    raise RuntimeError(f"Screen capture failed: {exc}") from exc
                try:
                    assert proc.stdin is not None
                    proc.stdin.write(data)
                except (BrokenPipeError, OSError) as exc:
                    raise RuntimeError("The video encoder stopped unexpectedly.") from exc
                frames += 1
                now_after = time.perf_counter()
                if now_after - last_emit >= 0.09:
                    last_emit = now_after
                    self.elapsed.emit(frames / fps)
                next_frame += interval
                if now_after - next_frame > 0.25:
                    next_frame = now_after + interval
        except Exception as exc:
            self._stop.set()
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass
            self.failed.emit(str(exc))
            return
        finally:
            if self.audio is not None:
                self.audio.stop()
            if sct is not None:
                try:
                    sct.close()
                except Exception:
                    pass
            returncode = -1
            if proc is not None:
                try:
                    if proc.stdin:
                        proc.stdin.close()
                except Exception:
                    pass
                try:
                    returncode = proc.wait(timeout=25)
                except Exception:
                    try:
                        proc.terminate()
                        returncode = proc.wait(timeout=5)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
            if log_file:
                try:
                    log_file.flush()
                    log_file.close()
                except Exception:
                    pass

        if frames == 0:
            self.failed.emit("No frames were captured. Try selecting the area again.")
            return
        if returncode != 0 or not self.output_path.exists() or self.output_path.stat().st_size == 0:
            detail = ""
            try:
                detail = log_path.read_text(encoding="utf-8", errors="ignore").strip()
            except Exception:
                pass
            self.failed.emit(f"Could not finish the recording. {(detail or f'FFmpeg exited with code {returncode}.')[-300:]}")
            return

        duration = frames / fps
        has_audio = False
        audio_error = None
        wav_path = self.output_path.with_suffix(".wav")
        if self.audio is not None:
            self.audio.stop()
            self.audio.join(2.5)
            if self.audio.error:
                audio_error = self.audio.error
            elif not wav_path.exists() or wav_path.stat().st_size <= 44:
                audio_error = "No system sound was captured."
            else:
                ok, why = _mux_audio(self.output_path, wav_path, duration, self.audio.lead_offset, self.audio.frames)
                has_audio = ok
                if not ok:
                    audio_error = why
            try:
                wav_path.unlink(missing_ok=True)
            except Exception:
                pass

        info = {
            "path": str(self.output_path),
            "width": max(2, width - (width % 2)),
            "height": max(2, height - (height % 2)),
            "fps": fps,
            "frames": frames,
            "duration": duration,
            "size_bytes": self.output_path.stat().st_size,
            "recorded_at": time.time(),
            "has_audio": has_audio,
        }
        if audio_error and not has_audio:
            info["audio_error"] = audio_error
        try:
            log_path.unlink(missing_ok=True)
        except Exception:
            pass
        self.done.emit(str(self.output_path), info)


class ScreenRecorder(QObject):
    """Public controller for one live recording."""

    started = Signal()
    elapsed = Signal(float)
    finished = Signal(str, dict)
    failed = Signal(str)

    def __init__(self, region: dict, fps: int, output_path: str | Path, *, record_audio: bool = False, parent=None):
        super().__init__(parent)
        self.region = dict(region)
        self.fps = int(fps)
        self.output_path = Path(output_path)
        self.record_audio = bool(record_audio)
        self._thread: _CaptureThread | None = None
        self._audio: LoopbackAudioRecorder | None = None
        self._wav_path: Path | None = None
        self._stop_requested = False
        self._finished = False

    def start(self) -> None:
        ensure_data_dirs()
        self._stop_requested = False
        self._finished = False
        self._audio = None
        self._wav_path = None

        if self.record_audio:
            wav_path = self.output_path.with_suffix(".wav")
            self._wav_path = wav_path
            try:
                wav_path.unlink(missing_ok=True)
            except Exception:
                pass
            audio = LoopbackAudioRecorder(wav_path)
            audio.start()
            ready = audio.wait_ready(1.8)
            if not ready or audio.error:
                audio.stop()
                audio.join(0.5)
                message = audio.error or "System sound could not be started."
                try:
                    wav_path.unlink(missing_ok=True)
                except Exception:
                    pass
                QTimer.singleShot(0, lambda m=message: self._on_failed(f"System sound could not be recorded: {m}"))
                return
            self._audio = audio

        self._thread = _CaptureThread(self.region, self.fps, self.output_path, self._audio, self)
        self._thread.elapsed.connect(self.elapsed)
        self._thread.done.connect(self._on_done)
        self._thread.failed.connect(self._on_failed)
        self._thread.start()
        self.started.emit()

    def stop(self) -> None:
        if not self._thread or self._finished:
            return
        self._stop_requested = True
        if self._audio is not None:
            self._audio.stop()
        self._thread.request_stop()

    def _on_done(self, path: str, info: dict) -> None:
        if self._finished:
            return
        self._finished = True
        self.finished.emit(path, info)

    def _on_failed(self, message: str) -> None:
        if self._finished:
            return
        self._finished = True
        if self._audio is not None:
            self._audio.stop()
            self._audio.join(0.5)
        if self._wav_path is not None:
            try:
                self._wav_path.unlink(missing_ok=True)
            except Exception:
                pass
        self.failed.emit(message)

    def shutdown(self) -> None:
        if self._audio is not None:
            self._audio.stop()
        if self._thread and self._thread.isRunning():
            self._thread.request_stop()
            self._thread.wait(3000)


class ClipExporter(QObject):
    """Export the kept range as MP4, optionally keeping or dropping its sound."""

    progress = Signal(int)
    finished = Signal(str, dict)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, source_path, output_path, start: float, end: float, fps: float,
                 width: int, height: int, source_duration: float = 0.0,
                 include_audio: bool = False, parent=None):
        super().__init__(parent)
        self.source_path = str(source_path)
        self.output_path = Path(output_path)
        self.start_time = max(0.0, float(start))
        self.end_time = max(self.start_time, float(end))
        self.duration = max(0.001, self.end_time - self.start_time)
        self.fps = float(fps or 30.0)
        self.width = int(width)
        self.height = int(height)
        self.source_duration = float(source_duration or 0.0)
        self.include_audio = bool(include_audio)
        self._proc: QProcess | None = None
        self._partial: Path | None = None
        self._cancelled = False
        self._is_copy = False

    def start(self) -> None:
        try:
            self.output_path.parent.mkdir(parents=True, exist_ok=True)
            self._partial = self.output_path.with_name(self.output_path.stem + ".saving.mp4")
            try:
                self._partial.unlink(missing_ok=True)
            except Exception:
                pass
            full_end = self.source_duration > 0 and self.end_time >= self.source_duration - max(0.02, 0.75 / self.fps)
            self._is_copy = bool(self.start_time <= 0.004 and (self.source_duration <= 0 or full_end))
            cmd = [ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-y"]
            if self._is_copy:
                cmd += ["-i", self.source_path, "-map", "0:v:0"]
                if self.include_audio:
                    cmd += ["-map", "0:a:0?", "-c", "copy"]
                else:
                    cmd += ["-an", "-c:v", "copy"]
                cmd += ["-movflags", "+faststart", str(self._partial)]
            else:
                cmd += [
                    "-ss", f"{self.start_time:.5f}", "-i", self.source_path, "-t", f"{self.duration:.5f}",
                    "-map", "0:v:0",
                ]
                if self.include_audio:
                    cmd += ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "160k"]
                else:
                    cmd += ["-an"]
                cmd += [
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(self._partial),
                ]
            self._proc = QProcess(self)
            self._proc.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
            self._proc.readyReadStandardOutput.connect(self._read_progress)
            self._proc.finished.connect(self._on_finished)
            self._proc.errorOccurred.connect(self._on_error)
            self._proc.start(cmd[0], cmd[1:])
            self.progress.emit(3 if not self._is_copy else 20)
        except Exception as exc:
            self.failed.emit(f"Could not start saving: {exc}")

    def _read_progress(self) -> None:
        if not self._proc:
            return
        text = bytes(self._proc.readAllStandardOutput()).decode("utf-8", errors="ignore")
        times = re.findall(r"out_time_us=(\d+)", text) or re.findall(r"out_time_ms=(\d+)", text)
        if times:
            try:
                seconds = int(times[-1]) / 1_000_000.0
                self.progress.emit(5 + int(clamp(seconds / self.duration, 0.0, 1.0) * 90))
            except Exception:
                pass
        if "progress=end" in text:
            self.progress.emit(98)

    def _on_error(self, error) -> None:
        if not self._cancelled and error == QProcess.ProcessError.FailedToStart:
            self.failed.emit("FFmpeg could not be started. Reinstall the app's dependencies and try again.")

    def _on_finished(self, exit_code: int, exit_status) -> None:
        if self._cancelled:
            return
        stderr = ""
        if self._proc:
            try:
                stderr = bytes(self._proc.readAllStandardError()).decode("utf-8", errors="ignore").strip()
            except Exception:
                pass
        if exit_code == 0 and self._partial and self._partial.exists() and self._partial.stat().st_size > 0:
            try:
                os.replace(self._partial, self.output_path)
            except Exception as exc:
                self.failed.emit(f"Could not place the saved file. Is it open in another app? ({exc})")
                return
            info = {
                "path": str(self.output_path),
                "duration": self.duration,
                "fps": self.fps,
                "width": self.width,
                "height": self.height,
                "size_bytes": self.output_path.stat().st_size,
                "saved_at": time.time(),
                "trimmed": not self._is_copy,
                "has_audio": self.include_audio,
            }
            self.progress.emit(100)
            self.finished.emit(str(self.output_path), info)
        else:
            try:
                if self._partial:
                    self._partial.unlink(missing_ok=True)
            except Exception:
                pass
            self.failed.emit(f"Saving failed. {(stderr[-320:] if stderr else f'FFmpeg exited with code {exit_code}.')}")

    def cancel(self) -> None:
        if self._cancelled:
            return
        self._cancelled = True
        if self._proc is not None:
            try:
                self._proc.kill()
            except Exception:
                pass
        try:
            if self._partial:
                self._partial.unlink(missing_ok=True)
        except Exception:
            pass
        self.cancelled.emit()