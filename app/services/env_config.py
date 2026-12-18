"""Secure environment file (.env) management, masking, and live runtime reload.

Allows the Dakini UI to view non-secret status and update local .env settings
(Gemini API/Auth keys, SMTP credentials, LLM preferences, webhook & scraper knobs)
without ever exposing secrets in HTTP responses, logs, SQLite, or frontend assets.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import httpx
from dotenv import dotenv_values, load_dotenv

from app.config import BASE_DIR


@dataclass(frozen=True)
class EnvFieldSpec:
    key: str
    section: str  # ai | email | scraper | storage
    label: str
    secret: bool = False
    value_type: str = "str"  # str | int | float | bool | enum
    default: str = ""
    choices: tuple[str, ...] = ()
    min_val: Optional[float] = None
    max_val: Optional[float] = None
    description: str = ""


ENV_FIELDS: tuple[EnvFieldSpec, ...] = (
    # --- AI & LLM Providers ---
    EnvFieldSpec(
        key="GEMINI_API_KEY",
        section="ai",
        label="Gemini API / Auth Key",
        secret=True,
        description="Google AI Studio key (supports both new AQ. Auth Keys and AIza keys). Powers Scraper AI, CDE, and Email Personalization.",
    ),
    EnvFieldSpec(
        key="GEMINI_MODEL",
        section="ai",
        label="Default Gemini Model",
        value_type="str",
        default="gemini-3.8-flash",
        choices=("gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-4-hydrogen"),
        description="Primary Gemini model used for structured extraction, CDE research, and email drafting.",
    ),
    EnvFieldSpec(
        key="CDE_GEMINI_MODEL",
        section="ai",
        label="CDE Gemini Model",
        value_type="str",
        default="gemini-3.8-flash",
        choices=("gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-4-hydrogen"),
        description="Model override used by the 6-stage Customer Discovery Engine.",
    ),
    EnvFieldSpec(
        key="CDE_LLM_PROVIDER",
        section="ai",
        label="CDE LLM Provider",
        value_type="enum",
        default="none",
        choices=("none", "gemini", "anthropic", "openai"),
        description="Select 'gemini' to enable AI synthesis & verification in the CDE Workbench, or 'none' for deterministic mode.",
    ),
    EnvFieldSpec(
        key="CDE_RESEARCH_PROVIDER",
        section="ai",
        label="CDE Research Provider",
        value_type="enum",
        default="auto",
        choices=("auto", "dakini_crawler", "tavily", "local_corpus"),
        description="Evidence collection source for CDE runs.",
    ),
    EnvFieldSpec(
        key="EMAIL_LLM_PROVIDER",
        section="ai",
        label="Email Outreach LLM Provider",
        value_type="enum",
        default="auto",
        choices=("auto", "none", "gemini", "anthropic", "openai"),
        description="'auto' automatically uses Gemini when GEMINI_API_KEY is configured, otherwise falls back deterministically.",
    ),
    EnvFieldSpec(
        key="EMAIL_LLM_MODEL",
        section="ai",
        label="Email LLM Model Override",
        value_type="str",
        default="",
        description="Optional model override specifically for outbound email generation (leave blank to share GEMINI_MODEL).",
    ),
    EnvFieldSpec(
        key="AI_EXTRACTION_TIMEOUT_SECONDS",
        section="ai",
        label="AI Extraction Timeout (sec)",
        value_type="float",
        default="10.0",
        min_val=1.0,
        max_val=120.0,
        description="Timeout per website page extraction call to Gemini.",
    ),
    EnvFieldSpec(
        key="ANTHROPIC_API_KEY",
        section="ai",
        label="Anthropic API Key (Optional)",
        secret=True,
        description="Used only if CDE_LLM_PROVIDER or EMAIL_LLM_PROVIDER is set to 'anthropic'.",
    ),
    EnvFieldSpec(
        key="OPENAI_API_KEY",
        section="ai",
        label="OpenAI API Key (Optional)",
        secret=True,
        description="Used only if CDE_LLM_PROVIDER or EMAIL_LLM_PROVIDER is set to 'openai'.",
    ),
    # --- Email / SMTP & Outreach ---
    EnvFieldSpec(
        key="SMTP_HOST",
        section="email",
        label="SMTP Host",
        default="",
        description="e.g. smtp.gmail.com or smtp.office365.com (leave blank for draft/preview mode).",
    ),
    EnvFieldSpec(
        key="SMTP_PORT",
        section="email",
        label="SMTP Port",
        value_type="int",
        default="587",
        min_val=1,
        max_val=65535,
    ),
    EnvFieldSpec(
        key="SMTP_SECURITY",
        section="email",
        label="SMTP Security",
        value_type="enum",
        default="starttls",
        choices=("starttls", "ssl", "none"),
    ),
    EnvFieldSpec(
        key="SMTP_USERNAME",
        section="email",
        label="SMTP Username",
        default="",
    ),
    EnvFieldSpec(
        key="SMTP_PASSWORD",
        section="email",
        label="SMTP Password / App Password",
        secret=True,
        description="16-character Gmail App Password or SMTP relay secret. Stored only in .env.",
    ),
    EnvFieldSpec(
        key="EMAIL_FROM_ADDRESS",
        section="email",
        label="Default From Email",
        default="",
    ),
    EnvFieldSpec(
        key="EMAIL_FROM_NAME",
        section="email",
        label="Default Display Name",
        default="",
    ),
    EnvFieldSpec(
        key="EMAIL_DAILY_LIMIT",
        section="email",
        label="Daily Send Limit",
        value_type="int",
        default="50",
        min_val=1,
        max_val=10000,
    ),
    EnvFieldSpec(
        key="EMAIL_SEND_DELAY_SECONDS",
        section="email",
        label="Delay Between Sends (sec)",
        value_type="float",
        default="2.0",
        min_val=0.0,
        max_val=300.0,
    ),
    EnvFieldSpec(
        key="EMAIL_COOLDOWN_DAYS",
        section="email",
        label="Duplicate Cooldown (days)",
        value_type="int",
        default="30",
        min_val=0,
        max_val=3650,
    ),
    EnvFieldSpec(
        key="EMAIL_DEFAULT_APPROVAL_MODE",
        section="email",
        label="Default Approval Mode",
        value_type="enum",
        default="manual",
        choices=("manual", "automatic"),
    ),
    EnvFieldSpec(
        key="EMAIL_PUBLIC_BASE_URL",
        section="email",
        label="Public Unsubscribe Base URL",
        default="http://127.0.0.1:8000",
    ),
    EnvFieldSpec(
        key="EMAIL_OUTREACH_API_KEY",
        section="email",
        label="Outreach Admin API Key",
        secret=True,
        description="Optional API key required in X-Outreach-API-Key header to authorize sending/admin routes.",
    ),
    EnvFieldSpec(
        key="EMAIL_OUTREACH_ALLOW_LOCAL_UNAUTH",
        section="email",
        label="Allow Loopback Sends Without API Key",
        value_type="bool",
        default="false",
        description="Permit localhost browser/API send calls without X-Outreach-API-Key during local testing.",
    ),
    # --- Scraper, Search & Webhooks ---
    EnvFieldSpec(
        key="TAVILY_API_KEY",
        section="scraper",
        label="Tavily Search API Key (Optional)",
        secret=True,
        description="Optional web-research enrichment for CDE.",
    ),
    EnvFieldSpec(
        key="SERPAPI_API_KEY",
        section="scraper",
        label="SerpApi Key (Optional)",
        secret=True,
        description="Optional Google search discovery fallback for Scraper.",
    ),
    EnvFieldSpec(
        key="WEBHOOK_URL",
        section="scraper",
        label="Default Webhook URL",
        default="",
    ),
    EnvFieldSpec(
        key="WEBHOOK_BATCH_SIZE",
        section="scraper",
        label="Webhook Batch Size",
        value_type="int",
        default="10",
        min_val=1,
        max_val=1000,
    ),
    # --- Database / Supabase ---
    EnvFieldSpec(
        key="USE_SUPABASE",
        section="storage",
        label="Enable Supabase Dual-Sync",
        value_type="bool",
        default="false",
    ),
    EnvFieldSpec(
        key="SUPABASE_URL",
        section="storage",
        label="Supabase Project URL",
        default="",
    ),
    EnvFieldSpec(
        key="SUPABASE_KEY",
        section="storage",
        label="Supabase Key (Service Role / Anon)",
        secret=True,
    ),
)

ENV_SPEC_MAP: dict[str, EnvFieldSpec] = {f.key: f for f in ENV_FIELDS}

PLACEHOLDER_VALUES: dict[str, set[str]] = {
    "GEMINI_API_KEY": {"your-gemini-api-key-here", "your_gemini_api_key", "replace_me"},
    "SUPABASE_URL": {"https://your-project-id.supabase.co"},
    "SUPABASE_KEY": {"your-supabase-service-role-or-anon-key"},
}


def resolve_env_file(env_path: Optional[str | Path] = None) -> Path:
    if env_path:
        return Path(env_path)
    override = os.getenv("DAKINI_ENV_FILE", "").strip()
    if override:
        return Path(override)
    return BASE_DIR / ".env"


def is_placeholder_value(key: str, value: str) -> bool:
    clean = (value or "").strip()
    if not clean:
        return True
    return clean.lower() in PLACEHOLDER_VALUES.get(key, set())


def detect_gemini_key_format(api_key: str) -> str:
    clean = (api_key or "").strip()
    if is_placeholder_value("GEMINI_API_KEY", clean):
        return "Not set"
    if clean.startswith("AQ."):
        return "Google Auth Key (AQ.)"
    if clean.startswith("AIza"):
        return "Standard API Key (AIza)"
    return "Custom Key"


def mask_secret_value(key: str, value: str) -> str:
    """Return a non-recoverable masked indicator suitable for UI display."""
    clean = (value or "").strip()
    if is_placeholder_value(key, clean):
        return ""
    if len(clean) <= 6:
        return "••••••"
    return f"••••••••{clean[-4:]}"


def _read_effective_values(env_file: Path) -> dict[str, str]:
    """Read current values combining existing .env file + live os.environ overrides."""
    file_vals: dict[str, str] = {}
    if env_file.is_file():
        parsed = dotenv_values(str(env_file))
        for k, v in parsed.items():
            if v is not None:
                file_vals[k] = str(v)

    result: dict[str, str] = {}
    for spec in ENV_FIELDS:
        env_v = os.getenv(spec.key)
        raw = env_v if env_v is not None else file_vals.get(spec.key, spec.default)
        raw = (raw or "").strip()
        if spec.key == "SUPABASE_URL" and is_placeholder_value(spec.key, raw):
            raw = ""
        result[spec.key] = raw
    return result


def get_env_config_status(env_path: Optional[str | Path] = None) -> dict[str, Any]:
    """Return full safe environment status and non-secret values (never returns raw secrets)."""
    env_file = resolve_env_file(env_path)
    vals = _read_effective_values(env_file)

    fields_out: dict[str, dict[str, Any]] = {}
    for spec in ENV_FIELDS:
        val = vals.get(spec.key, spec.default)
        if spec.secret:
            configured = not is_placeholder_value(spec.key, val)
            entry: dict[str, Any] = {
                "key": spec.key,
                "section": spec.section,
                "label": spec.label,
                "secret": True,
                "value_type": spec.value_type,
                "configured": configured,
                "masked_preview": mask_secret_value(spec.key, val),
                "description": spec.description,
            }
            if spec.key == "GEMINI_API_KEY":
                entry["key_format"] = detect_gemini_key_format(val)
        else:
            entry = {
                "key": spec.key,
                "section": spec.section,
                "label": spec.label,
                "secret": False,
                "value_type": spec.value_type,
                "value": val if val != "" else spec.default,
                "default": spec.default,
                "choices": list(spec.choices),
                "description": spec.description,
            }
        fields_out[spec.key] = entry

    gemini_ready = bool(fields_out["GEMINI_API_KEY"]["configured"])
    return {
        "env_file_exists": env_file.is_file(),
        "env_file_name": env_file.name,
        "gemini_configured": gemini_ready,
        "gemini_key_format": fields_out["GEMINI_API_KEY"].get("key_format", "Not set"),
        "gemini_model": fields_out["GEMINI_MODEL"]["value"],
        "cde_llm_provider": fields_out["CDE_LLM_PROVIDER"]["value"],
        "email_llm_provider": fields_out["EMAIL_LLM_PROVIDER"]["value"],
        "smtp_configured": bool(
            fields_out["SMTP_HOST"]["value"]
            and fields_out["SMTP_USERNAME"]["value"]
            and fields_out["SMTP_PASSWORD"]["configured"]
        ),
        "fields": fields_out,
    }


def _validate_and_normalize_value(spec: EnvFieldSpec, raw_value: Any) -> str:
    if raw_value is None:
        return ""
    val = str(raw_value).strip()
    if "\n" in val or "\r" in val or "\x00" in val:
        raise ValueError(f"Invalid control character in {spec.key}.")

    if spec.value_type == "bool":
        low = val.lower()
        if low in {"1", "true", "yes", "on"}:
            return "true"
        if low in {"0", "false", "no", "off", ""}:
            return "false"
        raise ValueError(f"{spec.key} must be a boolean ('true' or 'false').")

    if spec.value_type == "enum":
        low = val.lower()
        if low not in spec.choices:
            raise ValueError(f"{spec.key} must be one of: {', '.join(spec.choices)}.")
        return low

    if spec.value_type == "int":
        if not val:
            return spec.default
        try:
            num = int(val)
        except ValueError as exc:
            raise ValueError(f"{spec.key} must be an integer.") from exc
        if spec.min_val is not None and num < spec.min_val:
            raise ValueError(f"{spec.key} must be >= {int(spec.min_val)}.")
        if spec.max_val is not None and num > spec.max_val:
            raise ValueError(f"{spec.key} must be <= {int(spec.max_val)}.")
        return str(num)

    if spec.value_type == "float":
        if not val:
            return spec.default
        try:
            fnum = float(val)
        except ValueError as exc:
            raise ValueError(f"{spec.key} must be a number.") from exc
        if spec.min_val is not None and fnum < spec.min_val:
            raise ValueError(f"{spec.key} must be >= {spec.min_val}.")
        if spec.max_val is not None and fnum > spec.max_val:
            raise ValueError(f"{spec.key} must be <= {spec.max_val}.")
        return str(fnum)

    if spec.key == "GEMINI_API_KEY" and val:
        if len(val) < 8 or any(ch.isspace() for ch in val):
            raise ValueError("GEMINI_API_KEY cannot contain spaces or be shorter than 8 characters.")

    return val


def _format_env_value(val: str) -> str:
    if val == "":
        return ""
    if any(ch in val for ch in (" ", "\t", "#", '"', "'", "$")):
        escaped = val.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return val


def _write_env_updates(env_file: Path, normalized_updates: dict[str, str]) -> None:
    """Atomically update or create .env while preserving existing comments and ordering."""
    if env_file.is_file():
        lines = env_file.read_text(encoding="utf-8").splitlines()
    else:
        example_file = BASE_DIR / ".env.example"
        if example_file.is_file() and env_file == (BASE_DIR / ".env"):
            lines = example_file.read_text(encoding="utf-8").splitlines()
        else:
            lines = ["# Dakini AI Environment Configuration"]

    remaining = dict(normalized_updates)
    out_lines: list[str] = []
    assign_re = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#") or not stripped:
            out_lines.append(line)
            continue
        m = assign_re.match(line)
        if m and m.group(1) in remaining:
            k = m.group(1)
            new_v = remaining.pop(k)
            out_lines.append(f"{k}={_format_env_value(new_v)}")
        else:
            out_lines.append(line)

    if remaining:
        if out_lines and out_lines[-1].strip():
            out_lines.append("")
        out_lines.append("# Updated via Dakini UI Settings")
        for k, new_v in remaining.items():
            out_lines.append(f"{k}={_format_env_value(new_v)}")

    content = "\n".join(out_lines) + "\n"
    env_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = env_file.with_name(f"{env_file.name}.tmp.{os.getpid()}")
    tmp_file.write_text(content, encoding="utf-8")
    os.replace(tmp_file, env_file)


def reload_runtime_environment(
    *,
    env_path: Optional[str | Path] = None,
    updated_keys: Optional[dict[str, str]] = None,
    cde_engine: Any = None,
) -> dict[str, Any]:
    """Propagate updated environment values into live modules and singletons without restarting."""
    env_file = resolve_env_file(env_path)
    if updated_keys:
        for k, v in updated_keys.items():
            if v == "":
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    if env_file.is_file():
        load_dotenv(dotenv_path=str(env_file), override=True)
        # Ensure explicitly cleared keys stay cleared cleanly
        if updated_keys:
            for k, v in updated_keys.items():
                if v == "":
                    os.environ[k] = ""

    # Sync app.config globals cleanly for callers importing from app.config
    import app.config as app_cfg
    app_cfg.GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
    app_cfg.GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"
    try:
        app_cfg.AI_EXTRACTION_TIMEOUT_SECONDS = float(os.getenv("AI_EXTRACTION_TIMEOUT_SECONDS", "10.0"))
    except ValueError:
        pass
    app_cfg.DEFAULT_WEBHOOK_URL = os.getenv("WEBHOOK_URL", os.getenv("TARGET_WEBHOOK_URL", "")).strip()
    try:
        app_cfg.DEFAULT_WEBHOOK_BATCH_SIZE = max(1, int(os.getenv("WEBHOOK_BATCH_SIZE", "10")))
    except ValueError:
        pass
    app_cfg.USE_SUPABASE = os.getenv("USE_SUPABASE", "false").lower() in {"1", "true", "yes"}
    app_cfg.SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
    app_cfg.SUPABASE_KEY = (
        os.getenv("SUPABASE_KEY", "")
        or os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
        or os.getenv("SUPABASE_ANON_KEY", "")
    )

    # Clear cached failed Gemini keys inside scraper extraction so corrected keys retry immediately
    from app.services.extraction import clear_failed_gemini_keys_cache
    clear_failed_gemini_keys_cache()

    # Sync Supabase live client if used
    try:
        from app.services.supabase_client import SUPABASE_CLIENT
        SUPABASE_CLIENT.url = app_cfg.SUPABASE_URL
        SUPABASE_CLIENT.key = app_cfg.SUPABASE_KEY
    except Exception:
        pass

    # Sync CDE defaults and live engine singleton in place
    warnings_out: list[str] = []
    try:
        import app.cde.config as cde_cfg
        cde_cfg.DAKINI_GEMINI_API_KEY = app_cfg.GEMINI_API_KEY
        cde_cfg.DAKINI_GEMINI_MODEL = app_cfg.GEMINI_MODEL

        if cde_engine is not None:
            from app.cde.config import Settings as CDESettings
            from app.cde.llm import LLMUnavailable, NullProvider, get_llm as get_cde_llm

            new_settings = CDESettings(
                research_provider=os.getenv("CDE_RESEARCH_PROVIDER", "auto").strip() or "auto",
                llm_provider=os.getenv("CDE_LLM_PROVIDER", "none").strip() or "none",
                gemini_api_key=app_cfg.GEMINI_API_KEY or os.getenv("CDE_GEMINI_API_KEY") or None,
                gemini_model=os.getenv("CDE_GEMINI_MODEL", app_cfg.GEMINI_MODEL).strip() or app_cfg.GEMINI_MODEL,
                anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or os.getenv("CDE_ANTHROPIC_API_KEY") or None,
                openai_api_key=os.getenv("OPENAI_API_KEY") or os.getenv("CDE_OPENAI_API_KEY") or None,
                tavily_api_key=os.getenv("TAVILY_API_KEY") or os.getenv("CDE_TAVILY_API_KEY") or None,
            )
            cde_engine.settings = new_settings
            try:
                cde_engine.llm = get_cde_llm(new_settings)
            except LLMUnavailable as exc:
                cde_engine.llm = NullProvider()
                warnings_out.append(f"CDE LLM fell back to deterministic mode: {exc}")
    except Exception as exc:
        warnings_out.append(f"CDE engine reload note: {exc}")

    return {"reloaded": True, "warnings": warnings_out}


def update_env_config(
    updates: dict[str, Any],
    *,
    clear_keys: Optional[list[str]] = None,
    env_path: Optional[str | Path] = None,
    cde_engine: Any = None,
) -> dict[str, Any]:
    """Validate updates against ENV_FIELDS allowlist, write .env atomically, and hot-reload runtime."""
    env_file = resolve_env_file(env_path)
    normalized: dict[str, str] = {}
    clear_set = set(clear_keys or [])

    for k in clear_set:
        if k not in ENV_SPEC_MAP:
            raise ValueError(f"Unsupported configuration key in clear_keys: '{k}'.")
        normalized[k] = ""

    for raw_k, raw_v in (updates or {}).items():
        if raw_k not in ENV_SPEC_MAP:
            raise ValueError(f"Unsupported configuration key: '{raw_k}'.")
        if raw_k in clear_set:
            continue
        spec = ENV_SPEC_MAP[raw_k]
        val_str = _validate_and_normalize_value(spec, raw_v)
        # Never erase an existing secret simply because a UI password input was submitted blank
        if spec.secret and val_str == "":
            continue
        normalized[raw_k] = val_str

    # Keep CDE_GEMINI_MODEL aligned when only GEMINI_MODEL is passed explicitly
    if "GEMINI_MODEL" in normalized and "CDE_GEMINI_MODEL" not in normalized and "CDE_GEMINI_MODEL" not in clear_set:
        normalized["CDE_GEMINI_MODEL"] = normalized["GEMINI_MODEL"]

    if normalized or not env_file.is_file():
        _write_env_updates(env_file, normalized)

    reload_info = reload_runtime_environment(
        env_path=env_file,
        updated_keys=normalized,
        cde_engine=cde_engine,
    )
    status = get_env_config_status(env_path=env_file)
    status["updated_keys"] = sorted(normalized.keys())
    status["warnings"] = reload_info.get("warnings", [])
    return status


def test_gemini_connection(
    *,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    env_path: Optional[str | Path] = None,
    transport: Optional[httpx.BaseTransport] = None,
) -> dict[str, Any]:
    """Verify Gemini API key connectivity using Google's x-goog-api-key header without logging secrets."""
    env_file = resolve_env_file(env_path)
    vals = _read_effective_values(env_file)
    candidate_key = (api_key or "").strip() or vals.get("GEMINI_API_KEY", "").strip()
    target_model = (model or "").strip() or vals.get("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"

    if is_placeholder_value("GEMINI_API_KEY", candidate_key):
        return {
            "connected": False,
            "configured": False,
            "provider": "gemini",
            "model": target_model,
            "key_format": "Not set",
            "message": "GEMINI_API_KEY is not configured.",
            "error": "No valid Gemini API key provided or saved in .env.",
        }

    key_fmt = detect_gemini_key_format(candidate_key)
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{target_model}:generateContent"
    payload = {
        "contents": [{"role": "user", "parts": [{"text": "Reply with OK"}]}],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 8},
    }

    t0 = time.monotonic()
    try:
        with httpx.Client(transport=transport, timeout=12.0) as client:
            resp = client.post(
                endpoint,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": candidate_key,
                },
                json=payload,
            )
        latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
    except Exception as exc:
        latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
        return {
            "connected": False,
            "configured": True,
            "provider": "gemini",
            "model": target_model,
            "key_format": key_fmt,
            "latency_ms": latency_ms,
            "message": "Network error reaching Gemini API endpoint.",
            "error": str(exc)[:220],
        }

    if resp.status_code == 200:
        return {
            "connected": True,
            "configured": True,
            "provider": "gemini",
            "model": target_model,
            "key_format": key_fmt,
            "latency_ms": latency_ms,
            "message": f"Connected to {target_model} using {key_fmt} ({latency_ms} ms).",
            "error": None,
        }

    err_snippet = ""
    try:
        body = resp.json()
        err_snippet = str((body.get("error") or {}).get("message") or resp.text)[:220]
    except Exception:
        err_snippet = resp.text[:220]

    return {
        "connected": False,
        "configured": True,
        "provider": "gemini",
        "model": target_model,
        "key_format": key_fmt,
        "latency_ms": latency_ms,
        "status_code": resp.status_code,
        "message": f"Gemini rejected request with HTTP {resp.status_code}.",
        "error": err_snippet,
    }
