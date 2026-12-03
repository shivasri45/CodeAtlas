import ipaddress
import os
from pathlib import Path
import re
import socket
from urllib.parse import urlparse

GITHUB_PATH_RE = re.compile(r"^/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
GIT_REF_RE = re.compile(r"^[A-Za-z0-9._/\-]{1,255}$")

IGNORED_DIRS = frozenset({
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    "dist",
    "build",
    ".next",
    ".nuxt",
    ".idea",
    ".vscode",
    "egg-info",
})

BINARY_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".svg", ".webp",
    ".pdf", ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar",
    ".whl", ".egg", ".so", ".dll", ".dylib", ".exe", ".bin", ".obj",
    ".o", ".a", ".lib", ".pyc", ".pyo", ".pyd", ".class", ".jar",
    ".db", ".sqlite", ".sqlite3", ".woff", ".woff2", ".ttf", ".otf",
    ".eot", ".mp3", ".mp4", ".wav", ".avi", ".mov", ".wasm", ".lock",
})

SECRET_FILENAME_PATTERNS = (
    re.compile(r"^\.env(\..+)?$", re.IGNORECASE),
    re.compile(r".*\.(pem|key|p12|pfx|jks|keystore)$", re.IGNORECASE),
    re.compile(r"^(id_rsa|id_dsa|id_ecdsa|id_ed25519)(\.pub)?$", re.IGNORECASE),
    re.compile(r"^(\.npmrc|\.pypirc|\.netrc|\.dockercfg)$", re.IGNORECASE),
    re.compile(r".*(secret|secrets|credential|credentials).*\.(json|ya?ml|toml|ini|txt|cfg)$", re.IGNORECASE),
)

SECRET_CONTENT_PATTERNS = (
    (re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----.*?-----END [^-]+-----", re.DOTALL), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GITHUB_PAT]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"), "[REDACTED_API_KEY]"),
)


class SecurityValidationError(ValueError):
    pass


def validate_github_url(repo_url: str) -> tuple[str, str]:
    raw = repo_url.strip()
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https":
        raise SecurityValidationError("Only HTTPS GitHub repository URLs are allowed")
    if parsed.username or parsed.password:
        raise SecurityValidationError("Credentials in repository URL are not allowed")
    if parsed.query or parsed.fragment or parsed.port is not None:
        raise SecurityValidationError("Query strings, fragments, and custom ports are not allowed")

    host = (parsed.hostname or "").lower()
    if host != "github.com":
        raise SecurityValidationError("Only github.com repository URLs are permitted")

    try:
        ipaddress.ip_address(host)
        raise SecurityValidationError("IP literal URLs are not allowed")
    except ValueError:
        pass

    match = GITHUB_PATH_RE.match(parsed.path)
    if not match:
        raise SecurityValidationError("Invalid GitHub repository path; expected https://github.com/<owner>/<repo>")

    owner, repo = match.group(1), match.group(2)
    if ".." in owner or ".." in repo or owner in {".", ".."} or repo in {".", ".."}:
        raise SecurityValidationError("Path traversal segments are not allowed in repository URL")

    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        for info in infos:
            addr = ipaddress.ip_address(info[4][0])
            if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved or addr.is_multicast:
                raise SecurityValidationError("Resolved host points to a disallowed internal IP address")
    except socket.gaierror:
        pass

    normalized_url = f"https://github.com/{owner}/{repo}.git"
    return normalized_url, f"{owner}/{repo}"


def validate_git_ref(ref: str | None) -> str | None:
    if ref is None:
        return None
    cleaned = ref.strip()
    if not cleaned:
        return None
    if cleaned.startswith("-") or ".." in cleaned or "\\" in cleaned:
        raise SecurityValidationError("Invalid Git ref format")
    if not GIT_REF_RE.match(cleaned):
        raise SecurityValidationError("Git ref contains disallowed characters")
    return cleaned


def is_ignored_dir(dir_name: str) -> bool:
    return dir_name in IGNORED_DIRS or dir_name.endswith(".egg-info")


def is_secret_file(rel_path: str) -> bool:
    filename = Path(rel_path).name
    if filename == ".env.example":
        return False
    return any(pattern.match(filename) for pattern in SECRET_FILENAME_PATTERNS)


def is_binary_file(file_path: Path) -> bool:
    if file_path.suffix.lower() in BINARY_EXTENSIONS:
        return True
    try:
        with file_path.open("rb") as fh:
            chunk = fh.read(8192)
        return b"\x00" in chunk
    except OSError:
        return True


def assert_safe_path(root: Path, candidate: Path) -> Path:
    if candidate.is_symlink() or os.path.islink(candidate):
        raise SecurityValidationError(f"Symlink blocked: {candidate}")
    resolved_root = root.resolve()
    resolved_candidate = candidate.resolve()
    if not resolved_candidate.is_relative_to(resolved_root):
        raise SecurityValidationError(f"Path traversal blocked: {candidate}")
    return resolved_candidate


def redact_secrets(text: str) -> str:
    redacted = text
    for pattern, replacement in SECRET_CONTENT_PATTERNS:
        redacted = pattern.sub(
            lambda match: replacement + "\n" * match.group(0).count("\n"),
            redacted,
        )
    return redacted
