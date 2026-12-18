"""The weekly competition (contract.json): when a week runs, which paid submissions count, the week's documents,
and what a settled week pays.

The competition runs from the contract's first_week on. While first_week is null it is closed: nothing paid then is a
submission, and no week is drawn or settled. A payment made before the first week starts is not one either. Until
the first week settles, the model pool's part of the weights goes to the contract's bootstrap_hotkey, if it names
one: the subnet owner's miner of the base model, on the contract's bootstrap_coldkey (bootstrapping). The data
providers' part is copied from the weights of the contract's provider_validator (providers_part).

A week runs from Tuesday 00:00 UTC to the next, on the chain's block timestamps: round_seconds 604,800 from
round_offset_seconds 432,000 (unix time 0 was a Thursday). Each paid commitment on the contract's channel is one
pack. A hotkey may submit submissions_per_day packs per UTC day, counted in chain order; later ones are refused,
and what they paid is not refunded.

Every pack is scored on the week's exam, which the validator draws from its pool as the subnet owner's exam file says
(draw). A pack's score is the mean of its documents' scores. A hotkey's best pack of the week is
also scored on the week's confirmation documents, as many again, made up the same way and of other invoices, whose
scores nobody is shown before the week settles: picking the best of many tries favours a lucky one, and the
confirmation is what the hotkey is paid on.

    Tue 00:00                                       Tue 00:00              Tue 12:00
    ───┬─────────────────────────────────────────────┬──────────────────────┬──────────────────►
       week w: packs paid in it are scored on         week w closes; what    week w settles: its shares
       week w's exam as they come, first in first     it queued is scored    hold until week w+1 settles
       out, and each hotkey's best is confirmed
"""
from __future__ import annotations

import random
from datetime import datetime, timezone

from .contract import EXAM_FIELDS

DAY_SECONDS = 86400
LATE_SECONDS = 43200  # a week settles at the latest this long after its settle time, without the packs not run yet
SAME_ANSWERS = 5  # documents that must tell two packs apart before identical answers on all of them make a copy
CAPTURES = ("scan", "photo")  # what a week may draw besides originals: an invoice scanned or photographed


def week_of(contract, t: float) -> int:
    """The week a time falls in."""
    return int((t - contract.round_offset_seconds) // contract.round_seconds)


def week_start(contract, week: int) -> int:
    return week * contract.round_seconds + contract.round_offset_seconds


def is_open(contract, week: int) -> bool:
    """Whether `week` is one of the competition's: the contract's first week or a later one. While the contract
    sets no first week, none is."""
    return contract.first_week is not None and week >= contract.first_week


def opens(contract) -> int | None:
    """When the competition opens: the start of the contract's first week. None while it sets none."""
    return None if contract.first_week is None else week_start(contract, contract.first_week)


def settle_time(contract, week: int) -> int:
    """When the shares of `week` are due: settle_seconds after it closes."""
    return week_start(contract, week + 1) + contract.settle_seconds


def bootstrapping(contract, settled_round: int | None, t: float) -> bool:
    """Whether the model pool's part of the weights goes to the contract's bootstrap_hotkey at time `t` whatever was
    settled: the contract names one, and the competition is closed, or its first week has not settled (`settled_round`:
    the last week this validator settled, or None) and it is not yet LATE_SECONDS past that week's settle time, by
    when a validator that keeps up has settled it. From then on the week's shares set that part, and the bootstrap
    hotkey has it only in a week that pays no model miner."""
    if getattr(contract, "bootstrap_hotkey", None) is None:
        return False
    if contract.first_week is None:
        return True
    if settled_round is not None and settled_round >= contract.first_week:
        return False
    return t < settle_time(contract, contract.first_week) + LATE_SECONDS


def mix(model: dict[int, float], providers: dict[int, float], data_share: float) -> dict[int, float]:
    """The miner weights from the two tracks, each uid -> weight summing to 1 (or empty): the model pool's track gets
    1 - data_share and the data providers' track data_share; a uid in both gets both. If one track is empty the other
    gets everything. In ascending uid order, each weight one product plus another, so every validator that runs this on
    the same tracks sets the same numbers."""
    if not providers:
        return dict(model)
    if not model:
        return dict(providers)
    rest = 1.0 - data_share
    return {uid: rest * model.get(uid, 0.0) + data_share * providers.get(uid, 0.0)
            for uid in sorted(set(model) | set(providers))}


COPY_SLACK = 0.01  # a copied part within this fraction of data_share is all of it: u16 rounding moves it far less


def providers_part(row: dict[int, int], kept, boot: int | None, data_share: float) -> dict[int, float]:
    """The data providers' track (uid -> weight summing to 1, or empty), copied from the provider validator's weights
    as the chain stores them (`row`: uid -> u16 value). Only the uids in `kept` are copied: those that can be a data
    provider, never one that can be in the model pool (a paid submitter, the bootstrap hotkey) nor the subnet owner's.

    With found = their values' sum and total = the whole row's: if found is at least (1 - COPY_SLACK) x data_share x
    total, the copied uids share the track in the row's proportions (q / found), so every copying validator pays them
    as the provider validator does. If it is less, each copied uid gets only what the provider validator set on it,
    q / (data_share x total), and the rest goes to `boot`, the bootstrap uid: that is the case of a provider validator
    that pays no provider, whose providers' part is on the bootstrap hotkey. Without one (`boot` None) the copied uids
    share the track. Nothing copied: {boot: 1.0}, or empty. If found is above data_share x total (a model miner this
    validator does not know yet), each copied uid gets less than the provider validator set, never more."""
    copied = {uid: row[uid] for uid in sorted(row) if uid in kept and uid != boot and row[uid] > 0}
    found, total = sum(copied.values()), sum(row.values())
    if not found:
        return {boot: 1.0} if boot is not None else {}
    if boot is None or found >= (1.0 - COPY_SLACK) * data_share * total:
        return {uid: q / found for uid, q in copied.items()}
    whole = data_share * total
    track = {uid: q / whole for uid, q in copied.items()}
    track[boot] = 1.0 - found / whole
    return dict(sorted(track.items()))


def utc(seconds: float) -> str:
    """A time of the chain's clock (unix seconds), in UTC to the minute."""
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def day_of(t: float) -> int:
    """The UTC day a time falls in, counted from 1970-01-01."""
    return int(t // DAY_SECONDS)


def tier_of(entry: dict) -> int | None:
    """The difficulty tier of a manifest entry ("tier07" is 7), or None."""
    label = entry.get("difficulty")
    if isinstance(label, str) and label.startswith("tier") and label[4:].isdigit():
        return int(label[4:])
    return None


def capture_of(entry: dict) -> str | None:
    """What a pool document is: "original" (no parent document, no augmentation steps), "photo" or "scan" (made
    from its parent document, with a "photo:…" or else a "scan:…" augmentation step, as the scorer's capture slices
    read them), or None (anything else, an altered copy say)."""
    steps = entry.get("augmentation") or []
    if not entry.get("parent_document_id"):
        return None if steps else "original"
    for kind in ("photo", "scan"):
        if any(isinstance(step, str) and step.startswith(f"{kind}:") for step in steps):
            return kind
    return None


def invoice_of(document) -> str:
    """The original a pool document descends from, itself for an original: an invoice's documents share one answer."""
    return document.root or document.entry.get("parent_document_id") or document.id


def need_exam(contract) -> None:
    """Refuse to draw or check a week without the exam's make-up, which only the validator's exam file gives."""
    if any(getattr(contract, name, None) is None for name in EXAM_FIELDS):
        raise ValueError(f"no exam file is loaded: under {contract.version} what a week's exam is made of is in the "
                         "subnet owner's exam file (--exam-file)")


def eligible(contract, entry: dict) -> bool:
    """Whether a pool document may be drawn: of exam_country, under one of exam_tiers, and an original or a scan or
    photo of one."""
    need_exam(contract)
    return (entry.get("country") == contract.exam_country and tier_of(entry) in contract.exam_tiers
            and capture_of(entry) is not None)


def draw(contract, pool: list, netuid: int, week: int, salt: str = "") -> tuple[list, list]:
    """The week's exam and confirmation documents: for each, documents_per_tier under each of exam_tiers, of which the
    matching exam_captures are scans or photos and the rest originals, in the order of exam_tiers. No two of them, in
    either, are of one invoice; an invoice with documents under several of exam_tiers is drawn under the lowest only.
    The same pool, subnet, week and `salt` always give the same documents; the validator's salt is the hash of the
    last block before the week begins, so nobody knows them before. Raises ValueError when the pool has too few
    invoices for the draw, or without the exam file."""
    need_exam(contract)
    invoices: dict[str, list] = {}
    for document in pool:
        if eligible(contract, document.entry):
            invoices.setdefault(invoice_of(document), []).append(document)
    by_tier: dict[int, list] = {tier: [] for tier in contract.exam_tiers}
    for key in sorted(invoices):
        tier = min(tier_of(d.entry) for d in invoices[key])
        members = sorted((d for d in invoices[key] if tier_of(d.entry) == tier), key=lambda d: d.id)
        by_tier[tier].append(([d for d in members if capture_of(d.entry) in CAPTURES],
                              [d for d in members if capture_of(d.entry) == "original"]))
    exam, confirm, short = [], [], []
    count = contract.documents_per_tier
    for tier, wanted in zip(contract.exam_tiers, contract.exam_captures):
        rng = random.Random(f"{contract.version}:{netuid}:{week}:{salt}:{tier}")
        found = by_tier[tier]
        rng.shuffle(found)
        # Invoices with only scans or photos, or only an original, are used first; one with both then serves
        # whichever is still short. So the draw succeeds whenever the invoices can fill it, the same in every week.
        captured = [captures for captures, originals in found if captures and not originals]
        plain = [originals for captures, originals in found if originals and not captures]
        both = [(captures, originals) for captures, originals in found if captures and originals]
        need_captured, need_plain = 2 * wanted, 2 * (count - wanted)
        take_captured = (captured + [captures for captures, _ in both])[:need_captured]
        lent = max(0, len(take_captured) - len(captured))   # invoices with both, taken for a scan or photo
        take_plain = (plain + [originals for _, originals in both[lent:]])[:need_plain]
        if len(take_captured) < need_captured or len(take_plain) < need_plain:
            short.append(f"difficulty {tier} needs {need_captured} scans or photos and {need_plain} originals, each of "
                         f"another invoice, and has {len(captured) + len(both)} invoices with a scan or photo and "
                         f"{len(plain) + len(both)} with an original, {len(found)} in all")
            continue
        picked = [rng.choice(captures) for captures in take_captured], [originals[0] for originals in take_plain]
        for part, half in ((exam, 0), (confirm, 1)):
            documents = (picked[0][half * wanted:(half + 1) * wanted]
                         + picked[1][half * (count - wanted):(half + 1) * (count - wanted)])
            rng.shuffle(documents)
            part += documents
    if short:
        raise ValueError(f"the pool has too few {contract.exam_country} invoices for a week: {'; '.join(short)}")
    return exam, confirm


def check_documents(contract, documents: list) -> None:
    """Refuse documents that are not an exam of the contract: each eligible, documents_per_tier under each of
    exam_tiers, the matching exam_captures of them scans or photos, and no two of one invoice."""
    need_exam(contract)
    tiers = [tier_of(d.entry) for d in documents]
    captured = [tier_of(d.entry) for d in documents if capture_of(d.entry) in CAPTURES]
    if (not all(eligible(contract, d.entry) for d in documents)
            or sorted(tiers) != sorted(t for t in contract.exam_tiers for _ in range(contract.documents_per_tier))
            or sorted(captured) != sorted(t for t, n in zip(contract.exam_tiers, contract.exam_captures)
                                          for _ in range(n))
            or len({invoice_of(d) for d in documents}) != len(documents)):
        raise ValueError(f"not an exam of {contract.version}: it must hold {contract.documents_per_tier} "
                         f"{contract.exam_country} documents under each of exam_tiers {contract.exam_tiers}, of which "
                         f"exam_captures {contract.exam_captures} in that order are scans or photos and the rest "
                         "originals, each of another invoice")


def check_week(contract, exam: list, confirm: list) -> None:
    """Refuse a week whose exam or confirmation documents are not an exam of the contract, or that share an invoice."""
    check_documents(contract, exam)
    check_documents(contract, confirm)
    if {invoice_of(d) for d in exam} & {invoice_of(d) for d in confirm}:
        raise ValueError(f"not a week of {contract.version}: its exam and confirmation documents share an invoice")


def mean_score(documents: list[dict]) -> float:
    """A pack's score: the mean of its documents' scores."""
    return sum(d["score"] for d in documents) / len(documents) if documents else 0.0


def same_answers(pack: list[dict], earlier: list[dict], base: list[dict], least: int = SAME_ANSWERS) -> bool:
    """Whether `pack` answered exactly as `earlier` did wherever the two could differ: on every document where one
    of them is wrong, unless both gave the base model's answer there, and on at least `least` such documents.

    Each is a list of documents, {"id", "answer" (a digest; None for no answer), "right"}. Two packs trained apart
    differ somewhere among their mistakes; a pack that repeats another's mistakes one for one behaves as that pack
    does, whatever its weights look like."""
    theirs = {d["id"]: d for d in earlier}
    plain = {d["id"]: d["answer"] for d in base}
    telling = 0
    for mine in pack:
        other = theirs.get(mine["id"])
        if other is None or mine["answer"] is None or other["answer"] is None or (mine["right"] and other["right"]):
            continue
        if mine["answer"] == other["answer"] == plain.get(mine["id"]):
            continue  # a mistake of the base model that both kept tells nothing
        if mine["answer"] != other["answer"]:
            return False
        telling += 1
    return telling >= least


def shares(contract, confirmed: dict[str, float], base: float) -> dict[str, float]:
    """hotkey -> its share of the week's pay, from each hotkey's confirmed score and the base model's score on the
    same documents. Only hotkeys whose score beats the base model's by more than the margin are paid: in
    proportion to their scores ("score"), or to how far they beat the base model ("gain"). Empty if none beats it."""
    paid = {hotkey: score for hotkey, score in confirmed.items() if score > base + contract.margin}
    amounts = {hotkey: score - base if contract.pay == "gain" else score for hotkey, score in paid.items()}
    total = sum(amounts.values())
    return {hotkey: amount / total for hotkey, amount in sorted(amounts.items())} if total > 0 else {}
