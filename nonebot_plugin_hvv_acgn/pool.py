"""Compatibility import for the original plugin pool module."""

from .catalog import BASE_ODDS, TIERS, Card, CardPool, PoolFormatError

__all__ = ["BASE_ODDS", "TIERS", "Card", "CardPool", "PoolFormatError"]
