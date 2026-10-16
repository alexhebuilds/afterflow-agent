"""Create a DashScope cloned voice for the existing digital-human sample."""

import argparse
import os
import sys

from app.voice_enrollment import EnrollmentError, enroll_voice

DEFAULT_API_URL = (
    "https://dashscope.aliyuncs.com/api/v1/services/audio/tts/customization"
)
DEFAULT_TARGET_MODEL = "qwen-audio-3.0-tts-flash"


def _default_target_model() -> str:
    if os.getenv("TTS_PROVIDER") == "dashscope" and os.getenv("TTS_MODEL"):
        return os.environ["TTS_MODEL"]
    return os.getenv("TTS_CLONE_TARGET_MODEL", DEFAULT_TARGET_MODEL)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Clone the existing Xiaoxu voice with DashScope.",
    )
    parser.add_argument("--sample-url", required=True, help="Public HTTPS URL of the 3-30s sample")
    parser.add_argument("--target-model", default=_default_target_model())
    parser.add_argument("--prefix", default="xiaoxu")
    parser.add_argument("--language", default="zh")
    parser.add_argument("--enable-preprocess", action="store_true")
    parser.add_argument("--api-url", default=os.getenv("TTS_ENROLLMENT_API_URL", DEFAULT_API_URL))
    parser.add_argument("--timeout", type=float, default=60.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    api_key = os.getenv("TTS_API_KEY") or os.getenv("DASHSCOPE_API_KEY", "")
    try:
        voice_id = enroll_voice(
            api_url=args.api_url,
            api_key=api_key,
            sample_url=args.sample_url,
            target_model=args.target_model,
            prefix=args.prefix,
            language=args.language,
            preprocess=args.enable_preprocess,
            timeout=args.timeout,
        )
    except EnrollmentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(voice_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
