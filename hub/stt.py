"""Transcribe a prepared WAV file with the local whisper.cpp CLI."""

import re
import subprocess
import tempfile
import unicodedata
import wave
from pathlib import Path


class TranscriptionError(Exception):
    """A WAV or Whisper error that can be reported in the console."""


LIGHT_COMMANDS = {
    "불켜줘": "불 켜줘",
    "불을켜줘": "불 켜줘",
    "불꺼줘": "불 꺼줘",
    "불을꺼줘": "불 꺼줘",
    "불꺼져": "불 꺼줘",
}


def light_command(text):
    text = unicodedata.normalize("NFC", text)
    key = "".join(
        char for char in text
        if not char.isspace() and not unicodedata.category(char).startswith("P")
    )
    return LIGHT_COMMANDS.get(key)


def timer_seconds_command(text):
    """Recognize a standalone request to set a timer in seconds."""
    match = re.fullmatch(
        r"(?:타이머(?:를)?\s*)?([1-9]|[1-5][0-9]|삼|세)\s*초\s*(?:로\s*)?"
        r"(?:맞춰|맞추어|설정해|바꿔)\s*줘[.!?…]*",
        unicodedata.normalize("NFC", text).strip(),
    )
    if match:
        return 3 if match[1] in ("삼", "세") else int(match[1])


def voice_command(text):
    seconds = timer_seconds_command(text)
    if seconds is not None:
        return f"타이머 {seconds}초로 맞춰줘"
    return light_command(text)


def transcribe(path, *, executable, model, timeout=15):
    path = Path(path).expanduser()
    try:
        with wave.open(str(path), "rb") as wav:
            if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
                raise TranscriptionError("16kHz·모노·16비트 PCM WAV가 필요합니다.")
            remaining = wav.getnframes()
            if not remaining:
                raise TranscriptionError("WAV에 오디오가 없습니다.")
            while remaining:
                frames = min(remaining, 16000)
                if len(wav.readframes(frames)) != frames * 2:
                    raise TranscriptionError("WAV 오디오 데이터가 중간에 잘렸습니다.")
                remaining -= frames
            if wav.readframes(1):
                raise TranscriptionError("WAV 끝에 불완전한 오디오 프레임이 있습니다.")
    except FileNotFoundError as error:
        raise TranscriptionError("WAV 파일을 찾을 수 없습니다.") from error
    except (OSError, EOFError, wave.Error) as error:
        raise TranscriptionError("WAV 파일을 읽을 수 없습니다.") from error

    try:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "transcript"
            subprocess.run(
                [str(executable), "-ng", "-t", "4", "-l", "ko",
                 "-m", str(model), "-f", str(path.resolve()), "-otxt", "-of", str(output)],
                check=True, timeout=timeout, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            return output.with_suffix(".txt").read_text(encoding="utf-8").strip()
    except subprocess.TimeoutExpired as error:
        raise TranscriptionError("Whisper 실행 시간이 초과됐습니다.") from error
    except (subprocess.CalledProcessError, OSError, UnicodeError) as error:
        raise TranscriptionError("Whisper 전사에 실패했습니다. 실행 파일과 모델 경로를 확인하세요.") from error
