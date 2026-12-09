from pathlib import Path

from pydantic import BaseModel


class Config(BaseModel):
    hvv_acgn_cards_path: Path = Path("data/hvv_acgn/cards.json")
    hvv_acgn_db_path: Path | None = None
    hvv_acgn_strict_tiers: bool = True
