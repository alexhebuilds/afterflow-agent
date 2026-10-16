"""Run redacted real-gateway probes without ever printing credentials."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
from PIL import Image, ImageDraw
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent.provider import candidate_text, structured
from app.asr import _audio_parameters
from app.config import get_settings
from app.image_generation import generate_content_image
from app.media import ffmpeg_executable, prepare_visual_inputs
from app.speech import _response_audio

PROBE_ERRORS = (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, RuntimeError)


class Observation(BaseModel):
    description: str


class ProbeRuntime:
    def __init__(self):
        self.usage: list[dict] = []

    def consume(self, _kind):
        pass

    def guard(self):
        pass

    def provider_usage(self, usage):
        self.usage.append(usage)


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def snippet(value: object, limit: int = 500) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return text[:limit]


def synthetic_image(path: Path) -> None:
    image = Image.new("RGB", (640, 360), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((60, 80, 280, 300), fill="#1f5a7a")
    draw.ellipse((360, 90, 560, 290), fill="#e59b34")
    draw.text((80, 25), "TraceWeave gateway visual probe", fill="black")
    image.save(path, format="PNG")


def synthetic_video(image_path: Path, video_path: Path) -> None:
    subprocess.run(
        [
            ffmpeg_executable(),
            "-v",
            "error",
            "-loop",
            "1",
            "-i",
            str(image_path),
            "-t",
            "2",
            "-r",
            "2",
            "-pix_fmt",
            "yuv420p",
            "-y",
            str(video_path),
        ],
        check=True,
        timeout=20,
    )


def failure_row(model: str, protocol: str, method: str, exc: Exception) -> dict:
    status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
    return {
        "model_id": model,
        "protocol": protocol,
        "request": method,
        "http_status": status,
        "status": "failed",
        "response_summary": type(exc).__name__,
        "raw_response_fragment": "",
        "timestamp": now_iso(),
    }


async def text_probe(model: str, role: str) -> dict:
    try:
        result = await candidate_text(
            "Answer in one short Chinese sentence.",
            "说明候选意见不能直接决定退款或质保。",
            role=role,
            explicit_model=model,
            max_tokens=2048,
        )
        return {
            "model_id": model,
            "protocol": result.protocol,
            "request": "POST /chat/completions",
            "http_status": result.status_code,
            "status": "success",
            "response_summary": result.content[:160],
            "raw_response_fragment": snippet(
                {"content": result.content, "usage": result.usage}
            ),
            "latency_ms": result.latency_ms,
            "candidate_only": result.candidate_only,
            "timestamp": now_iso(),
        }
    except PROBE_ERRORS as exc:
        return failure_row(model, "openai", "POST /chat/completions", exc)


async def visual_probe(image_path: Path) -> dict:
    runtime = ProbeRuntime()
    item = SimpleNamespace(id="visual-probe", path=str(image_path), mime="image/png")
    model = "hackathon/v_model/qwen-max"
    try:
        result = await structured(
            Observation,
            "Describe only visible shapes and colors.",
            {},
            runtime,
            images=[item],
            role="vision",
        )
        trace = runtime.usage[-1]["_traceweave"]
        return {
            "model_id": model,
            "protocol": trace["protocol"],
            "request": "POST /chat/completions image data URL",
            "http_status": trace["status_code"],
            "status": "success",
            "response_summary": result.description[:200],
            "raw_response_fragment": snippet(result.model_dump()),
            "latency_ms": trace["latency_ms"],
            "timestamp": now_iso(),
        }
    except PROBE_ERRORS as exc:
        return failure_row(model, "openai", "POST /chat/completions image data URL", exc)


async def video_probe(video_path: Path, frames: list, *, direct: bool) -> dict:
    runtime = ProbeRuntime()
    model = "hackathon/v_model/nova-pro" if direct else "hackathon/v_model/qwen-max"
    try:
        result = await structured(
            Observation,
            "Describe this short clip or its chronological sampled frames.",
            {},
            runtime,
            images=[] if direct else frames,
            videos=[SimpleNamespace(id="video-probe", path=str(video_path), mime="video/mp4")]
            if direct
            else [],
            role="video" if direct else "vision",
        )
        trace = runtime.usage[-1]["_traceweave"]
        return {
            "model_id": model,
            "protocol": trace["protocol"],
            "request": "POST /chat/completions video data URL"
            if direct
            else "POST /chat/completions FFmpeg frames",
            "http_status": trace["status_code"],
            "status": "success",
            "response_summary": result.description[:240],
            "raw_response_fragment": snippet(result.model_dump()),
            "latency_ms": trace["latency_ms"],
            "timestamp": now_iso(),
        }
    except PROBE_ERRORS as exc:
        return failure_row(
            model,
            "openai",
            "POST /chat/completions video data URL"
            if direct
            else "POST /chat/completions FFmpeg frames",
            exc,
        )


def tts_probe(output_dir: Path) -> tuple[dict, bytes]:
    settings = get_settings()
    model = settings.tts_model
    try:
        with httpx.Client(timeout=settings.tts_timeout) as client:
            response = client.post(
                settings.tts_api_url,
                headers={
                    "Authorization": f"Bearer {settings.effective_tts_api_key}",
                    "Content-Type": "application/json",
                    "x-model-provider": "dashscope_audio",
                },
                json={
                    "model": model,
                    "input": {
                        "text": "扫地机器人充不上电，请帮我检查。",
                        "voice": settings.tts_voice,
                        "format": "wav",
                        "sample_rate": 24000,
                    },
                },
            )
            response.raise_for_status()
            raw = response.json()
            audio = _response_audio(response, client, settings)
        audio_path = output_dir / "gateway-tts.wav"
        audio_path.write_bytes(audio)
        return (
            {
                "model_id": model,
                "protocol": "dashscope_audio",
                "request": "POST /openai_passthrough/services/audio/tts/SpeechSynthesizer",
                "http_status": response.status_code,
                "status": "success",
                "response_summary": f"wav_bytes={len(audio)}",
                "raw_response_fragment": snippet(raw),
                "artifact": str(audio_path),
                "timestamp": now_iso(),
            },
            audio,
        )
    except PROBE_ERRORS as exc:
        return failure_row(model, "dashscope_audio", "POST TTS", exc), b""


def asr_probe(audio: bytes) -> dict:
    settings = get_settings()
    model = settings.asr_model
    if not audio:
        return failure_row(model, "dashscope_audio", "POST ASR", RuntimeError("no TTS audio"))
    data_url = f"data:audio/wav;base64,{base64.b64encode(audio).decode()}"
    try:
        with httpx.Client(timeout=settings.asr_timeout) as client:
            response = client.post(
                settings.asr_api_url,
                headers={
                    "Authorization": f"Bearer {settings.effective_asr_api_key}",
                    "Content-Type": "application/json",
                    "x-model-provider": "dashscope_audio",
                },
                json={
                    "model": model,
                    "input": {
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "input_audio", "input_audio": {"data": data_url}}
                                ],
                            }
                        ]
                    },
                    "parameters": _audio_parameters(audio, "audio/wav"),
                },
            )
            response.raise_for_status()
            raw = response.json()
        text = str(raw.get("text") or raw.get("output", {}).get("text") or "")
        return {
            "model_id": model,
            "protocol": "dashscope_audio",
            "request": "POST /openai_passthrough/services/aigc/multimodal-generation/generate",
            "http_status": response.status_code,
            "status": "success" if text else "failed",
            "response_summary": text[:200],
            "raw_response_fragment": snippet(raw),
            "timestamp": now_iso(),
        }
    except PROBE_ERRORS as exc:
        return failure_row(model, "dashscope_audio", "POST ASR", exc)


def local_asr_fixture(output_dir: Path) -> bytes:
    say = shutil.which("say")
    if not say:
        return b""
    aiff = output_dir / "gateway-asr.aiff"
    wav = output_dir / "gateway-asr.wav"
    subprocess.run(
        [say, "-o", str(aiff), "扫地机器人充不上电，请帮我检查"],
        check=True,
        timeout=20,
    )
    subprocess.run(
        [
            ffmpeg_executable(),
            "-v",
            "error",
            "-i",
            str(aiff),
            "-ar",
            "16000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            "-y",
            str(wav),
        ],
        check=True,
        timeout=20,
    )
    return wav.read_bytes()


def image_generation_probe() -> dict:
    settings = get_settings()
    model = settings.image_generation_model
    try:
        result = generate_content_image(
            "帮助文档插图：白色背景上的蓝色圆角扫地机器人，简洁技术示意图",
            "help_document",
            "1K",
        )
        return {
            "model_id": model,
            "protocol": "openai-images",
            "request": "POST /v1/images/generations",
            "http_status": 200,
            "status": "success",
            "response_summary": f"content_id={result['content_id']}; non_evidence",
            "raw_response_fragment": snippet(result),
            "artifact": result["url"],
            "timestamp": now_iso(),
        }
    except PROBE_ERRORS as exc:
        return failure_row(model, "openai-images", "POST /v1/images/generations", exc)


async def run(output: Path) -> dict:
    settings = get_settings()
    output.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for model, role in (
        ("hackathon/v_model/glm-5.2", "review"),
        ("hackathon/v_model/deepseek-v4-pro", "review"),
        ("hackathon/v_model/deepseek-v4.1-flash", "classify"),
        ("hackathon/v_model/kimi-k3", "long_context"),
    ):
        rows.append(await text_probe(model, role))
    with tempfile.TemporaryDirectory(prefix="traceweave-gateway-") as temporary:
        root = Path(temporary)
        image_path = root / "visual.png"
        video_path = root / "same-source.mp4"
        synthetic_image(image_path)
        synthetic_video(image_path, video_path)
        rows.append(await visual_probe(image_path))
        settings.upload_dir = str(root / "uploads")
        Path(settings.upload_dir).mkdir()
        stored_video = Path(settings.upload_dir) / "video-probe"
        stored_video.write_bytes(video_path.read_bytes())
        attachment = SimpleNamespace(
            id="video-probe",
            sha256="gateway-video-probe",
            mime="video/mp4",
        )
        frames = list(prepare_visual_inputs([attachment]).inputs)
        baseline = await video_probe(video_path, frames, direct=False)
        direct = await video_probe(video_path, frames, direct=True)
        rows.extend([baseline, direct])
    tts, audio = tts_probe(output.parent)
    rows.append(tts)
    rows.append(asr_probe(audio or local_asr_fixture(output.parent)))
    rows.append(image_generation_probe())
    report = {
        "schema_version": "traceweave.gateway-verification.v1",
        "generated_at": now_iso(),
        "base_url": settings.llm_base_url,
        "credentials_redacted": True,
        "matrix": rows,
        "video_comparison": {
            "source": "same synthetic two-second MP4",
            "frame_baseline": baseline.get("response_summary", ""),
            "nova_direct": direct.get("response_summary", ""),
            "default_changed": False,
        },
    }
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = asyncio.run(run(args.output))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if all(row["status"] == "success" for row in report["matrix"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
