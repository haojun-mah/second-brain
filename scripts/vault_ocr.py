#!/usr/bin/env python3
"""Download an image from the vault and extract its text with OCR.

The ingester uses this to read screenshots — a pasted LeetCode problem, a whiteboard photo,
a diagram. Two OCR backends exist, chosen with SECOND_BRAIN_OCR_BACKEND:

    local    (default) RapidOCR (an ONNX port of PaddleOCR's models) on this machine.
             No network call, no external service: the image never leaves your computer.
    soclaas  A remote vision model over the OpenAI-compatible SoCLaaS API. THE IMAGE IS
             SENT TO THAT SERVICE. Opt in deliberately; see "Remote setup" below.

Usage:
    python3 scripts/vault_ocr.py "sources/assets/Pasted image 20260527203635.png"
    python3 scripts/vault_ocr.py "sources/assets/diagram.png" --json
    python3 scripts/vault_ocr.py --local /path/to/image.png
    SECOND_BRAIN_OCR_BACKEND=soclaas python3 scripts/vault_ocr.py --local shot.png

Output: plain text to stdout, one line per detected text region, in reading order.
With --json: [{"text": "...", "score": 0.97, "box": [[x,y],...]}, ...]

What --json means on each backend:
    local    One element per detected region, with RapidOCR's real per-region confidence
             and box.
    soclaas  The model returns one whole transcript, not per-region results. --json
             therefore emits exactly ONE element with "score": 1.0 and "box": null.
             There is no real per-region confidence or geometry, and none is invented.
             For the same reason --min-score is ignored on this backend: filtering on a
             placeholder confidence would be meaningless, so no region is ever dropped.

Local setup:
    python3 -m venv ~/.second-brain/ocrvenv
    ~/.second-brain/ocrvenv/bin/pip install rapidocr-onnxruntime

Then either run this script with that interpreter, or set SECOND_BRAIN_OCR_VENV so the
script can find it. rapidocr-onnxruntime must be installed on the local path only.

Remote setup (soclaas):
    SECOND_BRAIN_OCR_BACKEND=soclaas
    SOCLAAS_API_KEY=<your own SoCLaaS token>                    # required
    SOCLAAS_BASE_URL=https://soclaas-api.comp.nus.edu.sg/v1     # default
    SECOND_BRAIN_OCR_MODEL=qwen3-vl:32b                         # default

The remote path is stdlib only (urllib, base64, json) — it needs nothing installed and does
not require rapidocr. It POSTs to {SOCLAAS_BASE_URL}/chat/completions with temperature 0,
max_tokens 2048, and the image inline as data:image/<mime>;base64,... The model is asked for
a verbatim transcription in reading order — numbers, comparison operators and superscripts
preserved — with no commentary and no Markdown fence.

Failure behaviour: this script never falls back from remote to local, and never writes model
prose into an answer. A missing SOCLAAS_API_KEY, an unreachable or HTTP-erroring endpoint, a
response with no text, or a refusal ("I'm sorry, I cannot ...") exits non-zero with a message
on stderr. An empty transcript is an error, not an empty note.

Requires: MS_CLIENT_ID, MS_TENANT_ID, MS_REFRESH_TOKEN for OneDrive vault downloads (not
needed with --local). SECOND_BRAIN_OCR_BACKEND, SOCLAAS_API_KEY, SOCLAAS_BASE_URL and
SECOND_BRAIN_OCR_MODEL are read from the environment, or from .env in the repo root.
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

BACKEND_ENV = "SECOND_BRAIN_OCR_BACKEND"
BACKEND_LOCAL = "local"
BACKEND_SOCLAAS = "soclaas"

SOCLAAS_KEY_ENV = "SOCLAAS_API_KEY"
SOCLAAS_BASE_URL_ENV = "SOCLAAS_BASE_URL"
SOCLAAS_MODEL_ENV = "SECOND_BRAIN_OCR_MODEL"
DEFAULT_SOCLAAS_BASE_URL = "https://soclaas-api.comp.nus.edu.sg/v1"
DEFAULT_SOCLAAS_MODEL = "qwen3-vl:32b"
SOCLAAS_TIMEOUT_SECONDS = 120

OCR_PROMPT = (
    "Transcribe all text in this image verbatim, in reading order, exactly as it appears. "
    "Preserve numbers exactly and keep comparison operators intact (<, <=, >, >=, ==, !=). "
    "Preserve superscripts in caret form: write 10^5, never 105. Preserve the line breaks "
    "between distinct blocks of text. No commentary: do not summarise, translate, annotate, "
    "explain or add any words of your own. Do not wrap the output in Markdown fences. "
    "Output only the transcription. If the image contains no text at all, output nothing."
)

# Output that starts like one of these is the model talking, not the image. Refusing it is
# deliberately conservative: an image whose real text happens to start with "I'm sorry" is
# also refused on the remote backend, because writing a plausible apology into a note is a
# worse failure than asking the user to re-run with --backend-free local OCR.
REFUSAL_PREFIXES = (
    "i'm sorry",
    "i am sorry",
    "sorry,",
    "sorry.",
    "i cannot",
    "i can't",
    "i can not",
    "i am unable",
    "i'm unable",
    "i am not able",
    "i'm not able",
    "i won't",
    "i will not",
    "as an ai",
    "unable to transcribe",
)


class OcrConfigError(RuntimeError):
    """Bad backend configuration — the user must change an env var."""


class OcrError(RuntimeError):
    """The OCR request ran but produced no usable text."""


@dataclass(frozen=True)
class SoclaasConfig:
    """Everything the remote backend needs, resolved once from the environment."""

    api_key: str
    base_url: str
    model: str


def load_dotenv_if_available() -> None:
    """Pick up .env so the backend env vars work the way the docs say.

    _graph.load_env is a credential-free .env reader; only GraphClient needs OneDrive
    credentials. Import it lazily so this script still works if scripts/_graph.py is absent.
    """
    try:
        from _graph import load_env
    except ImportError:
        return
    load_env()


def ocr_backend() -> str:
    """Return the selected backend, defaulting to local, or raise OcrConfigError."""
    raw = os.environ.get(BACKEND_ENV, "").strip().lower()
    if not raw:
        return BACKEND_LOCAL
    if raw not in (BACKEND_LOCAL, BACKEND_SOCLAAS):
        raise OcrConfigError(
            f"{BACKEND_ENV}={raw!r} is not a known OCR backend. "
            f"Use '{BACKEND_LOCAL}' (default, runs on this machine) or "
            f"'{BACKEND_SOCLAAS}' (sends the image to a remote vision model)."
        )
    return raw


def soclaas_config() -> SoclaasConfig:
    """Resolve the remote backend's settings, or raise OcrConfigError naming the env var."""
    api_key = os.environ.get(SOCLAAS_KEY_ENV, "").strip()
    if not api_key:
        raise OcrConfigError(
            f"{SOCLAAS_KEY_ENV} is not set. The '{BACKEND_SOCLAAS}' OCR backend needs your "
            "own SoCLaaS token. Set it in .env or the environment, or unset "
            f"{BACKEND_ENV} to run OCR locally on this machine."
        )
    base_url = (
        os.environ.get(SOCLAAS_BASE_URL_ENV, "").strip() or DEFAULT_SOCLAAS_BASE_URL
    ).rstrip("/")
    model = os.environ.get(SOCLAAS_MODEL_ENV, "").strip() or DEFAULT_SOCLAAS_MODEL
    return SoclaasConfig(api_key=api_key, base_url=base_url, model=model)


def image_mime(image_path: str) -> str:
    """Best-effort image MIME type. Temp files and odd extensions fall back to PNG."""
    guessed = mimetypes.guess_type(image_path)[0] or ""
    return guessed if guessed.startswith("image/") else "image/png"


def build_soclaas_payload(
    image_bytes: bytes, mime: str, model: str = DEFAULT_SOCLAAS_MODEL
) -> dict:
    """Build the chat-completions body. Pure: no I/O, no env reads, easy to test."""
    encoded = base64.b64encode(image_bytes).decode("ascii")
    return {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": OCR_PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{encoded}"},
                    },
                ],
            }
        ],
        "temperature": 0,
        "max_tokens": 2048,
    }


def build_soclaas_request(
    config: SoclaasConfig, image_bytes: bytes, mime: str
) -> tuple[str, dict, dict]:
    """Build (url, headers, payload) for one OCR call. Pure apart from reading config."""
    url = f"{config.base_url}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {config.api_key}",
    }
    return url, headers, build_soclaas_payload(image_bytes, mime, config.model)


def refusal_prefix(text: str) -> str | None:
    """Return the matching refusal prefix if the output is model prose, else None."""
    head = " ".join(text.strip().split()[:12]).lower()
    for prefix in REFUSAL_PREFIXES:
        if head.startswith(prefix):
            return prefix
    return None


def extract_soclaas_text(body: str) -> str:
    """Pull choices[0].message.content out of a chat-completions body, or raise OcrError."""
    try:
        parsed = json.loads(body)
        content = parsed["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise OcrError(
            "SoCLaaS returned a response without choices[0].message.content "
            f"({body[:300].strip()!r})"
        ) from e
    if not isinstance(content, str):
        raise OcrError(
            "SoCLaaS returned a non-text message content; expected a plain transcription "
            f"string, got {type(content).__name__}"
        )
    return content.strip()


def run_soclaas_ocr(image_path: str, config: SoclaasConfig) -> list[dict]:
    """Send the image to SoCLaaS and return one synthetic region.

    The remote model has no per-region confidence or geometry, so the single returned region
    carries score 1.0 and box None. Both are placeholders, documented as such — never
    invented coordinates.
    """
    try:
        image_bytes = Path(image_path).read_bytes()
    except OSError as e:
        raise OcrError(f"cannot read {image_path}: {e}") from e
    if not image_bytes:
        raise OcrError(f"{image_path} is empty; nothing to OCR")

    url, headers, payload = build_soclaas_request(
        config, image_bytes, image_mime(image_path)
    )
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=SOCLAAS_TIMEOUT_SECONDS) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:500].strip()
        hint = ""
        if e.code in (401, 403):
            hint = f" Check {SOCLAAS_KEY_ENV}."
        raise OcrError(f"SoCLaaS OCR failed with HTTP {e.code} from {url}: {detail}{hint}") from e
    except urllib.error.URLError as e:
        raise OcrError(
            f"SoCLaaS OCR could not reach {url}: {e.reason}. "
            f"Check {SOCLAAS_BASE_URL_ENV} and your network."
        ) from e
    except TimeoutError as e:
        raise OcrError(
            f"SoCLaaS OCR timed out after {SOCLAAS_TIMEOUT_SECONDS}s at {url}."
        ) from e

    text = extract_soclaas_text(body)
    if not text:
        raise OcrError(
            f"SoCLaaS returned an empty transcription from {url}. Refusing to report "
            "success with no text."
        )
    prefix = refusal_prefix(text)
    if prefix:
        excerpt = " ".join(text.split())[:200]
        raise OcrError(
            "SoCLaaS answered with commentary or a refusal instead of a transcription "
            f"(starts with {prefix!r}): {excerpt!r}. Nothing was extracted; no model prose "
            "is reported as OCR output."
        )
    return [{"text": text, "score": 1.0, "box": None}]


def ensure_rapidocr() -> None:
    """Import RapidOCR, or explain precisely how to install it."""
    try:
        import rapidocr_onnxruntime  # noqa: F401
    except ImportError:
        venv = os.environ.get("SECOND_BRAIN_OCR_VENV", "").strip() or str(
            Path.home() / ".second-brain" / "ocrvenv"
        )
        venv_python = Path(venv) / "bin" / "python"
        if venv_python.is_file() and Path(sys.executable).resolve() != venv_python.resolve():
            print(f"re-executing under {venv_python}", file=sys.stderr)
            os.execv(str(venv_python), [str(venv_python), *sys.argv])

        print(
            "error: rapidocr-onnxruntime is not installed.\n\n"
            "  python3 -m venv ~/.second-brain/ocrvenv\n"
            "  ~/.second-brain/ocrvenv/bin/pip install rapidocr-onnxruntime\n\n"
            "Then re-run this script. If the venv lives elsewhere, set\n"
            "SECOND_BRAIN_OCR_VENV to its path.\n\n"
            f"Or set {BACKEND_ENV}={BACKEND_SOCLAAS} to use a remote vision model\n"
            "instead — that sends the image to SoCLaaS and needs no local packages.",
            file=sys.stderr,
        )
        sys.exit(1)


def run_ocr(image_path: str) -> list[dict]:
    """Run RapidOCR on a local file. Returns structured results."""
    from rapidocr_onnxruntime import RapidOCR

    engine = RapidOCR()
    result, _ = engine(image_path)
    if not result:
        return []

    out = []
    for box, text, score in result:
        out.append(
            {
                "text": text,
                "score": round(float(score), 4),
                "box": [[round(float(x), 1), round(float(y), 1)] for x, y in box],
            }
        )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Backends (set SECOND_BRAIN_OCR_BACKEND):\n"
            "  local    default. RapidOCR on this machine; the image stays on this machine.\n"
            "  soclaas  remote vision model. The image is sent to SoCLaaS. Needs\n"
            "           SOCLAAS_API_KEY; optional SOCLAAS_BASE_URL, SECOND_BRAIN_OCR_MODEL.\n"
            "\n"
            "On the soclaas backend --json emits one region with score 1.0 and box null:\n"
            "the remote model has no per-region confidence or boxes. Boxes are never faked,\n"
            "and --min-score is ignored because filtering on a placeholder is meaningless.\n"
        ),
    )
    parser.add_argument("vault_path", nargs="?", help="Image path relative to the vault root")
    parser.add_argument("--local", help="OCR a local file instead of downloading from the vault")
    parser.add_argument(
        "--json",
        action="store_true",
        help=(
            "Emit structured JSON instead of text. Array of {text, score, box}; on the "
            "soclaas backend it is a single element with score 1.0 and box null (no real "
            "per-region confidence or geometry exists remotely)."
        ),
    )
    parser.add_argument(
        "--min-score",
        type=float,
        default=0.0,
        help=(
            "Drop regions below this confidence (default: keep all). Local backend only in "
            "practice: the soclaas backend has no per-region score, so the threshold is "
            "ignored and nothing is filtered."
        ),
    )
    args = parser.parse_args()

    if not args.vault_path and not args.local:
        parser.error("give a vault path or --local <file>")

    load_dotenv_if_available()

    try:
        backend = ocr_backend()
    except OcrConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    remote: SoclaasConfig | None = None
    if backend == BACKEND_SOCLAAS:
        try:
            remote = soclaas_config()
        except OcrConfigError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        print(
            f"OCR backend: soclaas — the image will be sent to {remote.base_url} "
            f"({remote.model})",
            file=sys.stderr,
        )
    else:
        ensure_rapidocr()

    tmp_path = None
    if args.local:
        image_path = str(Path(args.local).expanduser())
        if not Path(image_path).is_file():
            print(f"error: no such file: {image_path}", file=sys.stderr)
            return 1
    else:
        from _graph import GraphClient, VaultError, load_env

        load_env()
        try:
            client = GraphClient()
            print(f"downloading {args.vault_path} ...", file=sys.stderr)
            data = client.download(args.vault_path)
        except VaultError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1

        suffix = Path(args.vault_path).suffix or ".png"
        fd, tmp_path = tempfile.mkstemp(suffix=suffix)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        image_path = tmp_path
        print(f"downloaded {len(data)} bytes", file=sys.stderr)

    try:
        if remote is not None:
            regions = run_soclaas_ocr(image_path, remote)
        else:
            regions = run_ocr(image_path)
    except Exception as e:  # noqa: BLE001 - surface any OCR failure plainly
        print(f"error: OCR failed: {e}", file=sys.stderr)
        return 1
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    # On the remote backend the score is a placeholder, so a threshold would be
    # meaningless: --min-score is deliberately ignored rather than "applied" to a fake 1.0.
    if remote is None and args.min_score > 0:
        regions = [r for r in regions if r["score"] >= args.min_score]

    if args.json:
        print(json.dumps(regions, indent=2, ensure_ascii=False))
    else:
        if not regions:
            print("(no text detected)")
        else:
            for r in regions:
                print(r["text"])

    return 0


if __name__ == "__main__":
    sys.exit(main())
