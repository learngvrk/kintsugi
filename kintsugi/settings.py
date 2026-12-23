"""Run settings from the environment (.env and the shell): mode, paths, service keys. No business numbers here:
those are in rules/ (kintsugi/policy.py).

Live is the default. Mock runs ONLY when asked for on purpose:
    streamlit run app.py mock           (web app; `-- mock` and `--mock` work too)
    python evals.py mock                (evals)
    KINTSUGI_MODE=mock pytest           (unit tests; tests/conftest.py sets it)
A KINTSUGI_MODE line in .env does NOT switch to mock, and live failures never fall back to mock.
"""
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    mock: bool
    db_path: Path
    knowledge_dir: Path
    business_name: str
    groq_api_key: str
    groq_api_key_2: str
    groq_model: str
    qdrant_url: str
    qdrant_api_key: str
    qdrant_collection: str
    langsmith_tracing: bool
    langsmith_api_key: str
    langsmith_project: str
    anthropic_api_key: str = ""
    llm_model: str = "groq:openai/gpt-oss-120b"   # LLM_MODEL=<provider>:<model>, see kintsugi/llm.py
    llm_backup_model: str = ""
    llm_effort: str = "medium"                    # Claude only: low | medium | high | xhigh | max
    agent_behind: bool = False   # KINTSUGI_AGENT=on: unmatched cases go to the agent instead of straight to staff

    @property
    def live(self):
        return not self.mock

    def missing_live_keys(self):
        """Keys live mode cannot run without. Shown in the UI; never a reason to switch to mock."""
        if self.mock:
            return []
        need = {"groq": ("GROQ_API_KEY", self.groq_api_key), "anthropic": ("ANTHROPIC_API_KEY", self.anthropic_api_key)}
        provider = self.llm_model.partition(":")[0] if ":" in self.llm_model else "groq"
        name, value = need.get(provider, ("LLM_MODEL", ""))
        return [] if value else [name]

    def mode_label(self):
        if self.mock:
            return "MOCK (launched with mock)"
        local = any(h in self.qdrant_url for h in ("localhost", "127.0.0.1"))
        provider = self.llm_model.partition(":")[0] if ":" in self.llm_model else "groq"
        parts = [{"anthropic": "Claude"}.get(provider, provider.title()), ("Qdrant (local)" if local else "Qdrant Cloud") if self.qdrant_url else "in-memory Qdrant"]
        if self.langsmith_tracing and self.langsmith_api_key:
            parts.append("LangSmith")
        return "LIVE (" + " + ".join(parts) + ")"


def load(argv=None, environ=None):
    """Read once at start-up. The shell's KINTSUGI_MODE is read BEFORE .env is loaded, so only the shell (or
    tests/conftest.py) can switch to mock this way, never an old line left in .env."""
    argv = sys.argv[1:] if argv is None else argv
    env = os.environ if environ is None else environ
    shell_mode = env.get("KINTSUGI_MODE", "").strip().lower()
    if environ is None:
        load_dotenv(ROOT / ".env")
    get = lambda k, d="": env.get(k, d)
    return Settings(
        mock=any(a.lower().lstrip("-") == "mock" for a in argv) or shell_mode == "mock",
        db_path=ROOT / get("KINTSUGI_DB", "data/kintsugi.db"),
        knowledge_dir=ROOT / "knowledge",
        business_name=get("BUSINESS_NAME", "Brightway"),
        groq_api_key=get("GROQ_API_KEY"), groq_api_key_2=get("GROQ_API_KEY_2"), groq_model=get("GROQ_MODEL", "openai/gpt-oss-120b"),
        anthropic_api_key=get("ANTHROPIC_API_KEY"),
        llm_model=get("LLM_MODEL") or "groq:" + get("GROQ_MODEL", "openai/gpt-oss-120b"),
        llm_backup_model=get("LLM_BACKUP_MODEL"), llm_effort=get("LLM_EFFORT", "medium").strip().lower(),
        qdrant_url=get("QDRANT_URL"), qdrant_api_key=get("QDRANT_API_KEY"),
        qdrant_collection=get("QDRANT_COLLECTION", "kintsugi_policies"),
        langsmith_tracing=get("LANGSMITH_TRACING").strip().lower() == "true",
        langsmith_api_key=get("LANGSMITH_API_KEY"), langsmith_project=get("LANGSMITH_PROJECT", "default"),
        agent_behind=get("KINTSUGI_AGENT", "off").strip().lower() in ("on", "true", "1"))


SETTINGS = load()
