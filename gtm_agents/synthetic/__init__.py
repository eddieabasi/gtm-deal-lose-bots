"""Synthetic CRM data. No real companies, people, or customer metrics."""

from gtm_agents.synthetic.generator import (
    DEFAULT_AS_OF,
    DEFAULT_COUNT,
    DEFAULT_SEED,
    generate_deals,
    load_deals,
    write_deals,
)

__all__ = [
    "DEFAULT_AS_OF",
    "DEFAULT_COUNT",
    "DEFAULT_SEED",
    "generate_deals",
    "load_deals",
    "write_deals",
]
