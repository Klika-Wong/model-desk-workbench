"""Offline, versioned prices. All amounts are decimal strings per unit tokens."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import re


METERS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens")
CATEGORIES = ("billed", "price_estimate", "subscription", "local_resources")


def instant(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("timezone required")
    return stamp.astimezone(timezone.utc).isoformat()


def decimal(value):
    # Bounded plain decimal text also excludes bool, float, negative and non-finite amounts.
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,18}(?:\.[0-9]{1,18})?", value):
        raise ValueError("expected nonnegative decimal string")
    return Decimal(value)


def checked_charges(charges):
    """Explicitly supplied receipts only. A provider token count is not a bill."""
    if not isinstance(charges, dict) or set(charges) - {"billed", "subscription", "local_resources"}:
        raise ValueError("invalid receipt category")
    for category, item in charges.items():
        if not isinstance(item, dict) or set(item) != {"amount", "unit"}:
            raise ValueError("invalid charge")
        decimal(item["amount"])
        unit = item["unit"]
        if not isinstance(unit, str) or not re.fullmatch(r"[\w./ -]{1,48}", unit) or not unit.strip():
            raise ValueError("invalid unit")
        if category == "billed" and not re.fullmatch(r"[A-Z]{3}", unit):
            raise ValueError("billing currency required")
    return charges


@dataclass(frozen=True)
class Price:
    host: str
    native_model_id: str
    billing_plan: str
    effective_from: str
    currency: str
    unit: int
    source: str
    verified_at: str
    input_tokens: str
    output_tokens: str
    cache_read_tokens: str | None = None
    cache_write_tokens: str | None = None
    reasoning_tokens: str | None = None
    cache_in_input: bool = True
    reasoning_in_output: bool = True

    def __post_init__(self):
        for key in ("host", "native_model_id", "billing_plan", "source"):
            field = getattr(self, key)
            if not isinstance(field, str) or not field.strip() or len(field) > 200:
                raise ValueError("invalid price identity")
        if not re.fullmatch(r"[A-Z]{3}", self.currency) or type(self.unit) is not int or self.unit not in (1, 1000, 1_000_000):
            raise ValueError("currency and explicit token unit required")
        if type(self.cache_in_input) is not bool or type(self.reasoning_in_output) is not bool:
            raise ValueError("boolean accounting flags required")
        for key in ("effective_from", "verified_at"):
            object.__setattr__(self, key, instant(getattr(self, key)))
        for key in METERS:
            rate = getattr(self, key)
            if rate is not None or key in METERS[:2]:
                decimal(rate)

    def estimate(self, counts, *, normalized=False):
        """An optional rate declares a separately priced meter, whose counter is required."""
        billable = {}
        for key in METERS:
            count = counts.get(key)
            if count is not None and (type(count) is not int or not 0 <= count < 2**63):
                return None
            rate = getattr(self, key)
            if (rate is not None and count is None) or (rate is None and count):
                return None
            if rate is not None:
                billable[key] = count
        if normalized or self.cache_in_input:
            billable["input_tokens"] -= billable.get("cache_read_tokens", 0) + billable.get("cache_write_tokens", 0)
        if normalized or self.reasoning_in_output:
            billable["output_tokens"] -= billable.get("reasoning_tokens", 0)
        if min(billable.values()) < 0:
            return None
        with localcontext() as ctx:
            ctx.prec = 64
            amount = sum(n * decimal(getattr(self, name)) for name, n in billable.items()) / self.unit
        return dict(amount=format(amount, "f"), unit=self.currency)


class PriceCatalog:
    def __init__(self, versions=()):
        self._versions = {}
        for price in versions:
            self.add(price)

    def add(self, price):
        key = (price.host, price.native_model_id, price.billing_plan)
        versions = self._versions.setdefault(key, {})
        if versions.setdefault(price.effective_from, price) != price:
            raise ValueError("conflicting price version")

    def snapshot(self, host, model, plan, at):
        when = instant(at)
        versions = self._versions.get((host, model, plan), {})
        stamp = max((key for key in versions if key <= when), default=None)
        return asdict(versions[stamp]) if stamp else None


def accounting(metadata, result):
    """Recompute against the pinned version, after applying any audited corrections."""
    amounts = dict.fromkeys(CATEGORIES)
    amounts.update(result.get("charges", {}))
    if metadata.get("record_origin") == "single_run":
        attempts = [a for a in result.get("failover_attempts", ()) if a.get("call_id")]
        if len(attempts) > 1:
            # Each attempt may use a different host, rate or currency.
            return dict.fromkeys(CATEGORIES)
    version = metadata.get("price_version")
    if not version:
        return amounts
    counts = {}
    for item in result["observations"]:
        metric = item["metric"]
        if metric in METERS:
            if metric in counts or item["quality"] == "estimated":
                return amounts  # no guessing about cumulative counters or multiple suppliers
            counts[metric] = item["value"]
    amounts["price_estimate"] = Price(**version).estimate(
        counts, normalized=metadata["usage_profile"] == "inclusive-native-v1")
    return amounts
