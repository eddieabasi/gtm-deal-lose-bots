"""Score predicted loss reasons against the golden synthetic set.

The numbers this prints are computed from that file. They are not a claim about
a live model or a customer.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from gtm_agents.domain import Deal
from gtm_agents.lose_bot.extract import HeuristicExtractor
from gtm_agents.synthetic.generator import load_deals


def default_golden_path() -> Path:
    cwd_path = Path("evals/golden/lost_deals.json")
    if cwd_path.exists():
        return cwd_path
    return Path(__file__).resolve().parents[2] / "evals" / "golden" / "lost_deals.json"


@dataclass
class LabelScore:
    label: str
    precision: float
    recall: float
    f1: float
    support: int


@dataclass
class EvalReport:
    extractor: str
    n: int
    accuracy: float
    macro_f1: float
    competitor_accuracy: float
    per_label: list[LabelScore] = field(default_factory=list)
    mismatches: list[dict] = field(default_factory=list)

    def render(self) -> str:
        lines = [
            "loss-reason eval",
            f"extractor: {self.extractor}",
            f"deals: {self.n}",
            f"accuracy: {self.accuracy:.3f}",
            f"macro_f1: {self.macro_f1:.3f}",
            f"competitor_accuracy: {self.competitor_accuracy:.3f}",
            "",
            f"{'label':<24}{'precision':>10}{'recall':>10}{'f1':>10}{'support':>10}",
        ]
        for row in self.per_label:
            lines.append(
                f"{row.label:<24}{row.precision:>10.3f}{row.recall:>10.3f}"
                f"{row.f1:>10.3f}{row.support:>10}"
            )
        if self.mismatches:
            lines.append("")
            lines.append("mismatches:")
            for miss in self.mismatches:
                deal_id = miss["deal_id"]
                expected = miss["expected"]
                predicted = miss["predicted"]
                lines.append(f"- {deal_id}: expected {expected}, predicted {predicted}")
        return "\n".join(lines)


def _f1(precision: float, recall: float) -> float:
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


def score_predictions(pairs: list[tuple[str, str | None]]) -> tuple[float, float, list[LabelScore]]:
    """Accuracy and macro F1 over labels that appear in the golden set."""
    if not pairs:
        return 0.0, 0.0, []
    correct = sum(1 for expected, predicted in pairs if expected == predicted)
    accuracy = correct / len(pairs)
    labels = sorted({expected for expected, _ in pairs})
    rows: list[LabelScore] = []
    for label in labels:
        tp = sum(1 for expected, predicted in pairs if expected == label and predicted == label)
        fp = sum(1 for expected, predicted in pairs if expected != label and predicted == label)
        fn = sum(1 for expected, predicted in pairs if expected == label and predicted != label)
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        rows.append(
            LabelScore(
                label=label,
                precision=precision,
                recall=recall,
                f1=_f1(precision, recall),
                support=tp + fn,
            )
        )
    macro = sum(row.f1 for row in rows) / len(rows) if rows else 0.0
    return accuracy, macro, rows


def run_eval(deals: list[Deal], extractor=None) -> EvalReport:
    extractor = extractor or HeuristicExtractor()
    labeled = [deal for deal in deals if deal.label_primary_reason]
    pairs: list[tuple[str, str | None]] = []
    mismatches = []
    competitor_hits = 0
    competitor_total = 0
    for deal in labeled:
        extraction = extractor.extract(deal)
        predicted = extraction.primary_reason
        expected = deal.label_primary_reason
        pairs.append((expected, predicted))  # type: ignore[arg-type]
        if predicted != expected:
            mismatches.append({"deal_id": deal.id, "expected": expected, "predicted": predicted})
        if deal.label_competitor is not None or extraction.competitor is not None:
            competitor_total += 1
            left = (deal.label_competitor or "").lower()
            right = (extraction.competitor or "").lower()
            if left == right:
                competitor_hits += 1
        elif deal.label_competitor is None and extraction.competitor is None:
            competitor_total += 1
            competitor_hits += 1
    accuracy, macro, per_label = score_predictions(pairs)
    competitor_accuracy = (competitor_hits / competitor_total) if competitor_total else 1.0
    return EvalReport(
        extractor=getattr(extractor, "name", "unknown"),
        n=len(labeled),
        accuracy=accuracy,
        macro_f1=macro,
        competitor_accuracy=competitor_accuracy,
        per_label=per_label,
        mismatches=mismatches,
    )


def load_golden(path: Path | None = None) -> list[Deal]:
    return load_deals(path or default_golden_path())


def confusion(pairs: list[tuple[str, str | None]]) -> dict[str, dict[str, int]]:
    table: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for expected, predicted in pairs:
        table[expected][predicted or "none"] += 1
    return {key: dict(value) for key, value in table.items()}
