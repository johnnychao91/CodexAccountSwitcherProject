"""Conservative disclosure controls for local task history and MCP responses."""
import os
import re

_SECRET = re.compile(
    r"(?i)(?:\b(?:sk-(?:proj-)?[\w-]{12,}|AIza[\w-]{20,}|gh[pousr]_[\w-]{15,}|"
    r"github_pat_[\w-]+|ya29\.[\w.-]+|eyJ[\w-]+\.eyJ[\w-]+\.[\w-]+)|"
    r"(?:bearer\s+|(?:api[_-]?key|access[_-]?token|refresh[_-]?token|id[_-]?token|"
    r"client[_-]?secret|password|authorization|private[_-]?key)[\"']?\s*[:=]\s*[\"']?)[^\s\"',;}]+)"
)
_PEM = re.compile(r"-----BEGIN [^-\n]*PRIVATE KEY-----.*?(?:-----END [^-\n]*PRIVATE KEY-----|\Z)", re.S)
_AUTH_HEADER = re.compile(r"(?i)\b(?:Bearer|Basic)\s+[\w./+=~-]+")
_QUOTED = re.compile(r"""(?ix)(?:api[_-]?key|access[_-]?token|refresh[_-]?token|id[_-]?token|
    client[_-]?secret|password|authorization|private[_-]?key)["']?\s*[:=]\s*
    (?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')""")


def redact(value):
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str):
        for pattern in (_PEM, _QUOTED, _AUTH_HEADER, _SECRET):
            value = pattern.sub("[REDACTED]", value)
        for key, secret in os.environ.items():
            if len(secret) >= 8 and re.search("TOKEN|PASSWORD|API.?KEY|SECRET", key, re.I):
                value = value.replace(secret, "[REDACTED]")
    return value


def private_file(path):
    return any(part.lower() in {".git", ".codex", ".gemini", ".claude", ".claude.json", ".credentials.json", ".ssh", ".aws", ".gnupg", ".env",
                                ".npmrc", ".netrc", ".git-credentials", "auth.json", "credentials.json",
                                "accounts.json", "id_rsa", "id_ed25519"}
               or part.lower().startswith((".claude.json.", ".credentials.json.", ".env.", "oauth_creds", "credentials.", "tokens."))
               or part.lower().endswith((".pem", ".key", ".pfx", ".p12", ".dpapi"))
               for part in path.parts)
