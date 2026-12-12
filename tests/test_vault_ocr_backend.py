#!/usr/bin/env python3
"""Tests for the pluggable OCR backend in scripts/vault_ocr.py.

No network, no pytest dependency, no rapidocr install. Run either way:

    python3 tests/test_vault_ocr_backend.py
    python3 -m pytest tests/test_vault_ocr_backend.py     # if pytest happens to be installed

The tests cover the remote (SoCLaaS) request builder, the refusal guard that keeps model
prose out of notes, the "fail loudly" paths, and that the default backend stays local.
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import sys
import tempfile
import urllib.error
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import vault_ocr  # noqa: E402

RELATED_ENV = (
    vault_ocr.BACKEND_ENV,
    vault_ocr.SOCLAAS_KEY_ENV,
    vault_ocr.SOCLAAS_BASE_URL_ENV,
    vault_ocr.SOCLAAS_MODEL_ENV,
    "SECOND_BRAIN_OCR_VENV",
)


@contextlib.contextmanager
def env(**values: str):
    """Set/clear the backend env vars for one test, then restore them."""
    saved = {name: os.environ.get(name) for name in RELATED_ENV}
    try:
        for name in RELATED_ENV:
            os.environ.pop(name, None)
        for name, value in values.items():
            os.environ[name] = value
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


class FakeResponse(io.BytesIO):
    """Minimal stand-in for the object urllib.request.urlopen returns."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


@contextlib.contextmanager
def fake_urlopen(result):
    """Replace urllib.request.urlopen with one that returns or raises `result`."""
    original = urllib.request.urlopen
    calls = []

    def fake(request, *args, **kwargs):
        calls.append(request)
        if isinstance(result, Exception):
            raise result
        return FakeResponse(json.dumps(result).encode() if not isinstance(result, bytes) else result)

    urllib.request.urlopen = fake
    try:
        yield calls
    finally:
        urllib.request.urlopen = original


def chat_body(text: str) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


@contextlib.contextmanager
def image_file(data: bytes = b""):
    """Create a throwaway image file inside a temp dir, so tests never touch the real tree."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "shot.png"
        path.write_bytes(data or png_bytes())
        yield str(path)


def png_bytes() -> bytes:
    # Not a real PNG: nothing decodes the bytes on this path, and the tests never send them.
    return b"\x89PNG\r\n\x1a\nfake-image-bytes"


# --------------------------------------------------------------------------- backend choice
def test_default_backend_is_local():
    with env():
        assert vault_ocr.ocr_backend() == "local"


def test_backend_env_selects_soclaas():
    with env(SECOND_BRAIN_OCR_BACKEND="soclaas"):
        assert vault_ocr.ocr_backend() == "soclaas"
    with env(SECOND_BRAIN_OCR_BACKEND="  Local  "):
        assert vault_ocr.ocr_backend() == "local"


def test_unknown_backend_names_the_env_var():
    with env(SECOND_BRAIN_OCR_BACKEND="tesseract"):
        try:
            vault_ocr.ocr_backend()
        except vault_ocr.OcrConfigError as e:
            assert "SECOND_BRAIN_OCR_BACKEND" in str(e)
            assert "tesseract" in str(e)
        else:
            raise AssertionError("unknown backend must raise OcrConfigError")


# --------------------------------------------------------------------------- remote config
def test_missing_api_key_names_the_env_var():
    with env(SECOND_BRAIN_OCR_BACKEND="soclaas"):
        try:
            vault_ocr.soclaas_config()
        except vault_ocr.OcrConfigError as e:
            assert "SOCLAAS_API_KEY" in str(e)
        else:
            raise AssertionError("a missing SOCLAAS_API_KEY must raise OcrConfigError")


def test_defaults_and_overrides():
    with env(SOCLAAS_API_KEY="tok"):
        config = vault_ocr.soclaas_config()
        assert config.base_url == "https://soclaas-api.comp.nus.edu.sg/v1"
        assert config.model == "qwen3-vl:32b"
    with env(
        SOCLAAS_API_KEY="tok",
        SOCLAAS_BASE_URL="https://example.test/v1/",
        SECOND_BRAIN_OCR_MODEL="qwen3-vl:8b",
    ):
        config = vault_ocr.soclaas_config()
        assert config.base_url == "https://example.test/v1"  # trailing slash trimmed
        assert config.model == "qwen3-vl:8b"


# --------------------------------------------------------------------------- payload builder
def test_payload_shape():
    image = png_bytes()
    payload = vault_ocr.build_soclaas_payload(image, "image/png")

    assert payload["model"] == "qwen3-vl:32b"
    assert payload["temperature"] == 0
    assert payload["max_tokens"] == 2048
    assert list(payload) == ["model", "messages", "temperature", "max_tokens"]

    messages = payload["messages"]
    assert len(messages) == 1 and messages[0]["role"] == "user"
    text_part, image_part = messages[0]["content"]
    assert text_part["type"] == "text"
    assert image_part["type"] == "image_url"

    url = image_part["image_url"]["url"]
    expected = "data:image/png;base64," + base64.b64encode(image).decode("ascii")
    assert url == expected
    assert base64.b64decode(url.split(",", 1)[1]) == image


def test_prompt_demands_verbatim_transcription():
    prompt = vault_ocr.OCR_PROMPT.lower()
    for phrase in ("verbatim", "reading order", "superscript", "10^5", "comparison operators"):
        assert phrase in prompt, phrase
    for required in ("no commentary", "do not summarise", "output only the transcription"):
        assert required in prompt, required


def test_request_targets_chat_completions_with_bearer_token():
    config = vault_ocr.SoclaasConfig(
        api_key="secret-token", base_url="https://example.test/v1", model="m1"
    )
    url, headers, payload = vault_ocr.build_soclaas_request(config, png_bytes(), "image/jpeg")
    assert url == "https://example.test/v1/chat/completions"
    assert headers["Authorization"] == "Bearer secret-token"
    assert headers["Content-Type"] == "application/json"
    assert payload["model"] == "m1"
    assert payload["messages"][0]["content"][1]["image_url"]["url"].startswith(
        "data:image/jpeg;base64,"
    )


def test_mime_type_falls_back_to_png():
    assert vault_ocr.image_mime("shot.png") == "image/png"
    assert vault_ocr.image_mime("shot.jpeg") == "image/jpeg"
    assert vault_ocr.image_mime("tmp1234") == "image/png"


# --------------------------------------------------------------------------- refusal guard
def test_refusal_prefix_matches_conversational_openers():
    for text in (
        "I'm sorry, but I can't help with that.",
        "I am sorry, I cannot read this image.",
        "I cannot transcribe this image.",
        "As an AI, I don't have access to the image.",
        "  I'm unable to process this request.",
        "Unable to transcribe the image.",
    ):
        assert vault_ocr.refusal_prefix(text) is not None, text


def test_refusal_prefix_leaves_real_transcriptions_alone():
    for text in (
        "1. Two Sum\nGiven an array of integers nums and an integer target...",
        "Constraints:\n0 <= nums[i] <= 100\n10^5 <= n\n-10^4 <= target",
        "Sorry seems to be the hardest word.\n\nReturn the indices.",
    ):
        assert vault_ocr.refusal_prefix(text) is None, text


def test_refusal_guard_is_deliberately_conservative():
    """A real transcription opening with an apology is refused rather than risk prose.

    Documented trade-off: the user re-runs with the local backend, which never had the
    problem. Writing an apology into a wiki page is the worse failure.
    """
    assert vault_ocr.refusal_prefix("I'm sorry to hear that. Return the indices.") is not None
    assert vault_ocr.refusal_prefix("I'm sorry is the note's title.") is not None


# --------------------------------------------------------------------------- response parsing
def test_extracts_message_content():
    body = json.dumps(chat_body("  1. Two Sum\n  nums  "))
    assert vault_ocr.extract_soclaas_text(body) == "1. Two Sum\n  nums"


def test_rejects_response_without_content():
    for body in (
        json.dumps({"choices": []}),
        json.dumps({"error": {"message": "bad model"}}),
        "not json at all",
        json.dumps(chat_body(None)),
    ):
        try:
            vault_ocr.extract_soclaas_text(body)
        except vault_ocr.OcrError:
            pass
        else:
            raise AssertionError(f"must reject: {body}")


# --------------------------------------------------------------------------- end to end (faked)
def test_remote_success_returns_one_synthetic_region():
    config = vault_ocr.SoclaasConfig(
        api_key="tok", base_url="https://example.test/v1", model="qwen3-vl:32b"
    )
    with image_file() as image, fake_urlopen(chat_body("1. Two Sum\n10^5 <= n")) as calls:
        regions = vault_ocr.run_soclaas_ocr(image, config)

    assert regions == [{"text": "1. Two Sum\n10^5 <= n", "score": 1.0, "box": None}]
    request = calls[0]
    assert request.full_url == "https://example.test/v1/chat/completions"
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == "Bearer tok"
    sent = json.loads(request.data)
    assert sent["temperature"] == 0 and sent["max_tokens"] == 2048


def test_remote_refusal_is_an_error_not_a_note():
    config = vault_ocr.SoclaasConfig(api_key="tok", base_url="https://example.test/v1", model="m")
    with image_file() as image, fake_urlopen(
        chat_body("I'm sorry, I cannot transcribe this image.")
    ):
        try:
            vault_ocr.run_soclaas_ocr(image, config)
        except vault_ocr.OcrError as e:
            assert "refusal" in str(e).lower() or "commentary" in str(e).lower()
        else:
            raise AssertionError("a refusal must raise, never return text")


def test_remote_empty_transcript_is_an_error():
    config = vault_ocr.SoclaasConfig(api_key="tok", base_url="https://example.test/v1", model="m")
    with image_file() as image, fake_urlopen(chat_body("   ")):
        try:
            vault_ocr.run_soclaas_ocr(image, config)
        except vault_ocr.OcrError as e:
            assert "empty" in str(e).lower()
        else:
            raise AssertionError("empty text must raise, not print nothing")


def test_http_error_names_the_status():
    config = vault_ocr.SoclaasConfig(api_key="tok", base_url="https://example.test/v1", model="m")
    http_error = urllib.error.HTTPError(
        "https://example.test/v1/chat/completions",
        401,
        "Unauthorized",
        {},
        io.BytesIO(b'{"error":"invalid token"}'),
    )
    with image_file() as image, fake_urlopen(http_error):
        try:
            vault_ocr.run_soclaas_ocr(image, config)
        except vault_ocr.OcrError as e:
            assert "401" in str(e)
            assert "SOCLAAS_API_KEY" in str(e)
        else:
            raise AssertionError("an HTTP error must raise")


def test_unreachable_endpoint_is_an_error():
    config = vault_ocr.SoclaasConfig(api_key="tok", base_url="https://nope.test/v1", model="m")
    with image_file() as image, fake_urlopen(urllib.error.URLError("name resolution failed")):
        try:
            vault_ocr.run_soclaas_ocr(image, config)
        except vault_ocr.OcrError as e:
            assert "SOCLAAS_BASE_URL" in str(e)
        else:
            raise AssertionError("an unreachable endpoint must raise")


# --------------------------------------------------------------------------- CLI wiring
def test_cli_remote_ignores_min_score():
    """--min-score must not drop the single synthetic region, even above 1.0."""
    argv = sys.argv
    stdout = io.StringIO()
    with image_file() as image:
        try:
            sys.argv = [
                "vault_ocr.py", "--local", image, "--json", "--min-score", "1.5",
            ]
            with env(SECOND_BRAIN_OCR_BACKEND="soclaas", SOCLAAS_API_KEY="tok"):
                stderr = contextlib.redirect_stderr(io.StringIO())
                with contextlib.redirect_stdout(stdout), stderr, fake_urlopen(
                    chat_body("1. Two Sum")
                ):
                    code = vault_ocr.main()
        finally:
            sys.argv = argv
    assert code == 0
    assert json.loads(stdout.getvalue()) == [{"text": "1. Two Sum", "score": 1.0, "box": None}]


def test_cli_remote_without_key_exits_before_ocr():
    """--local on the soclaas backend with no key must exit 1 naming SOCLAAS_API_KEY.

    rapidocr is not installed in this environment, so this also proves main() picks the
    remote path first instead of calling ensure_rapidocr().
    """
    argv = sys.argv
    stderr = io.StringIO()
    try:
        sys.argv = ["vault_ocr.py", "--local", "/nonexistent.png"]
        with env(SECOND_BRAIN_OCR_BACKEND="soclaas"):
            with contextlib.redirect_stderr(stderr):
                code = vault_ocr.main()
    finally:
        sys.argv = argv
    assert code == 1
    assert "SOCLAAS_API_KEY" in stderr.getvalue()


def test_cli_local_default_still_demands_rapidocr():
    argv = sys.argv
    stderr = io.StringIO()
    try:
        sys.argv = ["vault_ocr.py", "--local", "/nonexistent.png"]
        with env():
            with contextlib.redirect_stderr(stderr):
                code = vault_ocr.main()
    except SystemExit as e:  # ensure_rapidocr() exits directly
        code = e.code
    finally:
        sys.argv = argv
    assert code == 1
    assert "rapidocr-onnxruntime is not installed" in stderr.getvalue()


def main() -> int:
    tests = [
        (name, fn)
        for name, fn in sorted(globals().items())
        if name.startswith("test_") and callable(fn)
    ]
    failures = 0
    for name, fn in tests:
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - a test runner reports, it does not raise
            failures += 1
            print(f"FAIL {name}: {type(e).__name__}: {e}")
        else:
            print(f"ok   {name}")
    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
