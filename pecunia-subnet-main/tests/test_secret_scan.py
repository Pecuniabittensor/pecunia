"""No tracked file may look like it holds a secret.

A small scan of the files git tracks: key shapes (AWS, GitHub, Hugging Face, Stripe, Slack, Anthropic, Google), private-key blocks,
database URLs with a literal password, and tracked env, key, wallet or weights files. Failures name the file and line, never the matched
text. A line that must carry a fake value on purpose ends in `secret-scan: allow`.
"""
from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ALLOW = "secret-scan: allow"
MAX_BYTES = 2 * 1024 * 1024

# (pattern, what it is, exception): tracked file names that must never be in git at all.
FORBIDDEN_PATH = [
    (re.compile(r"(^|/)\.env(\.[^/]*)?$"), "an env file", re.compile(r"\.(example|sample|template)$")),
    (re.compile(r"\.(pem|key|p12|pfx|jks|safetensors|gguf|ckpt|pt|pth)$", re.I), "a key or weights file", None),
    (re.compile(r"(^|/)(\.local|wallets|\.bittensor)/"), "a local-secrets or wallet folder", None),
    (re.compile(r"(^|/)(coldkey|hotkey)[^/]*$", re.I), "a wallet key file", None),
    (re.compile(r"(^|/)id_(rsa|ed25519|ecdsa)$"), "an ssh private key", None),
]

CONTENT = [
    ("AWS access key id", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})\b")),
    ("Hugging Face token", re.compile(r"\bhf_[A-Za-z0-9]{30,}\b")),
    ("Stripe or webhook secret", re.compile(r"\b(sk|rk)_live_[A-Za-z0-9]{16,}|\bwhsec_[A-Za-z0-9]{20,}")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("Anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("OpenAI-style key", re.compile(r"\bsk-(proj-)?[A-Za-z0-9_-]{40,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("private key block", re.compile(r"-----BEGIN ((RSA|EC|DSA|OPENSSH|ENCRYPTED|PGP) )?PRIVATE KEY( BLOCK)?-----")),
    ("wallet mnemonic assignment", re.compile(r"""\b(mnemonic|seed_phrase|secret_phrase)\b["']?\s*[:=]\s*["'](\w+\s+){11,}\w+["']""", re.I)),
]
# A database URL with a literal password: scheme://user:password@host, where the password is not a variable, a placeholder or under 4 characters.
# The user and password groups are capped, so a hostile line of repeated `mysql://a:` cannot make the match quadratic.
DB_URL = re.compile(r"""\b(mysql|mariadb|postgres(?:ql)?|mongodb(?:\+srv)?|redis|amqp)s?://([^:/\s@'"`]{1,64}):([^@\s'"`]{1,128})@""", re.I)
PLACEHOLDER = re.compile(r"^(\$|\{|<|%|\*|x{3,}|\.{3}|…)|pass(word)?|secret|changeme|example|placeholder|your|redacted|dummy|fake|test|user|token|key|\[|\(|\\|#", re.I)

# Files whose fake database URLs are test fixtures, by path and kind. Keep this empty if you can.
KNOWN_FIXTURES: dict[str, list[str]] = {}


WINDOW = 2000
# Windows overlap by 256 characters, so a match cut by the end of one window is whole in the next. 256 must be above the longest match a pattern can make:
# the database URL is capped at 209 (scheme `mongodb+srvs` 12, `://` 3, user 64, `:` 1, password 128, `@` 1) and the mnemonic assignment is open-ended in the
# pattern but about 235 for 24 BIP39 words (8 letters at most) with one space each and the longest keyword. The tokens with an open `{n,}` match as soon as
# their minimum (61 at most) is inside a window. A database password over 128 characters (or a user name over 64) is therefore never reported: the cap is what keeps a hostile line linear.
STEP = WINDOW - 256


def scan_line(line: str) -> list[str]:
    if ALLOW in line:
        return []
    # A very long line (minified code, a hostile file) is read in overlapping windows, so no pattern works on more than WINDOW characters at once.
    if len(line) > WINDOW:
        return sorted({kind for i in range(0, len(line), STEP) for kind in scan_line(line[i : i + WINDOW])})
    kinds = [kind for kind, pattern in CONTENT if pattern.search(line)]
    kinds += ["database URL with a password" for m in DB_URL.finditer(line) if len(m.group(3)) >= 4 and not PLACEHOLDER.search(m.group(3))]
    return kinds


def scan_file(path: str, text: str | None) -> list[tuple[str, int, str]]:
    out = [(path, 0, f"tracked {what}") for pattern, what, exception in FORBIDDEN_PATH if pattern.search(path) and not (exception and exception.search(path))]
    if text is None:
        return out
    for number, line in enumerate(text.split("\n"), 1):
        out += [(path, number, kind) for kind in scan_line(line) if kind not in KNOWN_FIXTURES.get(path, [])]
    return out


def tracked_files() -> list[str]:
    done = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=True)
    return [name for name in done.stdout.decode().split("\0") if name]


def read_text(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None  # a tracked file that is gone from the working tree
    return None if b"\0" in data else data.decode("utf-8", errors="replace")


# Samples are built from pieces so that this file does not trip its own scan.
SAMPLES = [
    ("AWS access key id", "AKIA" + "ABCDEFGHIJKLMNOP"),
    ("GitHub token", "ghp_" + "a" * 36),
    ("Hugging Face token", "hf_" + "b" * 34),
    ("Stripe or webhook secret", "sk_live_" + "c" * 24),
    ("Slack token", "xoxb-" + "1234567890-abcdef"),
    ("Anthropic key", "sk-ant-" + "d" * 30),
    ("Google API key", "AIza" + "e" * 35),
    ("private key block", "-----BEGIN OPENSSH " + "PRIVATE KEY-----"),
    ("database URL with a password", "mysql://app:" + "Hunter2Hunter2" + "@127.0.0.1/db"),
]
CLEAN = ["DATABASE_URL=mysql://pecunia:${PASSWORD}@127.0.0.1/pecunia", "mysql://user:password@localhost/db", 'token = os.environ["HF_TOKEN"]']


@pytest.mark.parametrize(("kind", "sample"), SAMPLES)
def test_the_scan_catches_its_samples(kind: str, sample: str) -> None:
    assert kind in scan_line(f'x = "{sample}"')


@pytest.mark.parametrize("line", CLEAN)
def test_the_scan_leaves_placeholders_alone(line: str) -> None:
    assert scan_line(line) == []


def test_a_hostile_long_line_stays_fast_and_a_secret_at_its_end_is_found() -> None:
    hostile = "mysql://a:" * 20_000  # 200 KB on one line
    started = time.monotonic()
    kinds = scan_line(hostile + f'x = "{SAMPLES[1][1]}"')
    assert time.monotonic() - started < 1.0
    assert "GitHub token" in kinds


@pytest.mark.parametrize(
    ("kind", "sample"),
    [
        ("wallet mnemonic assignment", 'secret_phrase = "' + " ".join(["elephant"] * 24) + '"'),  # 24 words of 8 letters: 233 characters
        ("database URL with a password", "mongodb+srvs://" + "u" * 64 + ":" + ("Zq7" * 43)[:128] + "@h"),  # the longest URL the pattern can match: 209
    ],
)
def test_a_match_across_a_window_edge_is_found_at_every_offset(kind: str, sample: str) -> None:
    missed = [offset for offset in range(2 * STEP + 1) if kind not in scan_line(" " * offset + sample + " " * WINDOW)]
    assert missed == []


def test_the_allow_marker_and_the_file_rules() -> None:
    assert scan_line(f'x = "{SAMPLES[1][1]}"  # {ALLOW}') == []
    assert scan_file("a/.env", "A=1")
    assert not scan_file("a/.env.example", "A=1")
    assert scan_file("keys/server.pem", None)


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="not a git checkout (an image or an unpacked archive): nothing is tracked to read")
def test_no_tracked_file_holds_a_secret() -> None:
    problems = []
    for name in tracked_files():
        problems += scan_file(name, None if re.search(r"(^|/)[^/]*\.lock$", name) else read_text(ROOT / name))
    assert not problems, "secret-like content in tracked files (values not shown):\n" + "\n".join(f"  {f}{f':{n}' if n else ''}  {kind}" for f, n, kind in problems)
