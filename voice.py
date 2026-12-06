import base64
import os
import queue
import re
import subprocess
import threading
from typing import Optional

try:
    import pyttsx3
except Exception:
    pyttsx3 = None


def clean_for_speech(text: str, max_chars: int = 1800) -> str:
    """Quita Markdown y código para que la voz suene natural."""
    if not text:
        return ""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]", " ", text)
    text = re.sub(r"[*_#>|]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_chars]


class VoiceEngine:
    """Reproduce texto en voz alta en un hilo aparte sin bloquear la interfaz."""

    def __init__(self):
        self.enabled = False
        self._queue: "queue.Queue[Optional[str]]" = queue.Queue()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._proc: Optional[subprocess.Popen] = None
        self._engine = None
        self._lock = threading.Lock()
        self._start()

    def _start(self):
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    def _worker(self):
        if pyttsx3 is not None:
            try:
                engine = pyttsx3.init()
                engine.setProperty("rate", 185)
                self._engine = engine
                while True:
                    text = self._queue.get()
                    if text is None:
                        return
                    if not text:
                        continue
                    if self._stop_event.is_set():
                        self._stop_event.clear()
                        continue
                    try:
                        engine.say(text)
                        engine.runAndWait()
                    except Exception:
                        self._speak_with_powershell(text)
            except Exception:
                pass

        while True:
            text = self._queue.get()
            if text is None:
                return
            if not text:
                continue
            if self._stop_event.is_set():
                self._stop_event.clear()
                continue
            self._speak_with_powershell(text)

    def _speak_with_powershell(self, text: str):
        if os.name != "nt" or not text:
            return
        encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate = 1; "
            f"$t = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}')); "
            "$s.Speak($t);"
        )
        creationflags = 0x08000000
        proc = None
        with self._lock:
            try:
                proc = subprocess.Popen(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )
                self._proc = proc
            except Exception:
                return
        try:
            proc.wait()
        except Exception:
            pass
        finally:
            with self._lock:
                if self._proc is proc:
                    self._proc = None

    def say(self, text: str, force: bool = False):
        if not self.enabled and not force:
            return
        cleaned = clean_for_speech(text)
        if not cleaned:
            return
        self._stop_event.clear()
        self._queue.put(cleaned)

    def stop(self):
        self._stop_event.set()
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass
        engine = self._engine
        if engine is not None:
            try:
                engine.stop()
            except Exception:
                pass
        with self._lock:
            if self._proc and self._proc.poll() is None:
                try:
                    self._proc.terminate()
                except Exception:
                    pass

    def set_enabled(self, enabled: bool):
        self.enabled = enabled
        if not enabled:
            self.stop()

    def shutdown(self):
        self.stop()
        self._queue.put(None)
