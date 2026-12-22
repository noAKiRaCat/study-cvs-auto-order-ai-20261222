import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    sales: Path
    master: Path
    artifacts: Path
    source: str
    ollama: bool = False
    ollama_model: str = "qwen2.5:1.5b"
    ollama_timeout: float = 3.0

    @classmethod
    def load(cls):
        sales = ROOT / "data/lake/sales"
        source = "batch"
        if override := os.getenv("CVS_SALES_DIR"):
            sales = Path(override).resolve()
            source = "custom"
        elif not sales.exists():
            # Do not merge different runs or fill a partial production lake with demo rows.
            replays = list((ROOT / "batch/target").glob("replay-*/lake/sales"))
            if replays:
                sales = max(replays, key=lambda p: (len(list(p.glob("date=*/sales.parquet"))), str(p)))
                source = "replay"
        key = hashlib.sha256(str(sales).encode()).hexdigest()[:12]
        return cls(sales, ROOT / "data/master", ROOT / "data/analytics" / key, source,
                   os.getenv("CVS_OLLAMA", "0") == "1",
                   os.getenv("CVS_OLLAMA_MODEL", "qwen2.5:1.5b"))
