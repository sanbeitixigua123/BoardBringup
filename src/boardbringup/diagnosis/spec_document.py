"""Versioned, immutable bring-up specification documents and confirmation gates."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Literal

from boardbringup.ir.models import CircuitIR, FrozenModel

from .spec import BringupSpec

SpecStatus = Literal["draft", "confirmed", "stale"]
FieldSource = Literal["net_name", "topology", "component_template", "default_reference", "user_input"]
_POWER_RAIL_ROLES = frozenset({"POWER", "INPUT", "OUTPUT", "SUPPLY", "POWERINPUT", "RAIL"})


class FieldEvidence(FrozenModel):
    field_path: str
    candidate_value: object
    rule_id: str
    source: FieldSource
    evidence_ids: tuple[str, ...] = ()
    note: str = ""
    confirmed: bool = False


class CoverageEntry(FrozenModel):
    net_name: str
    included: bool = True
    exclusion_reason: str = ""


class UnresolvedItem(FrozenModel):
    item_id: str
    field_path: str
    reason: str
    blocking: bool = False


class SpecConfirmation(FrozenModel):
    confirmed_at_utc: str
    confirmed_revision: int
    content_hash: str
    acknowledged_defaults: bool = False


class SpecDocument(FrozenModel):
    schema_version: str = "1.0"
    doc_id: str
    snapshot_id: str
    pcb_uuid: str | None = None
    source_sha256: str = ""
    inference_rules_version: str = "1.0"
    revision: int = 1
    content_hash: str
    status: SpecStatus = "draft"
    spec: BringupSpec
    field_evidence: tuple[FieldEvidence, ...] = ()
    coverage: tuple[CoverageEntry, ...] = ()
    required_nets: tuple[str, ...] = ()
    unresolved_items: tuple[UnresolvedItem, ...] = ()
    confirmation: SpecConfirmation | None = None


def compute_spec_content_hash(spec: BringupSpec, coverage: Sequence[CoverageEntry],
                              required_nets: Sequence[str] = ()) -> str:
    payload = {"spec": spec.model_dump(mode="json"),
               "coverage": [item.model_dump(mode="json") for item in coverage],
               "required_nets": list(required_nets)}
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _unresolved(spec: BringupSpec, coverage: Sequence[CoverageEntry],
                required_nets: Sequence[str] = ()) -> tuple[UnresolvedItem, ...]:
    items: list[UnresolvedItem] = []
    entries = {entry.net_name: entry for entry in coverage}
    required = set(required_nets)
    for net_name in required_nets:
        if net_name not in entries:
            items.append(UnresolvedItem(item_id=f"coverage:{net_name}",
                field_path=f"coverage[{net_name}]",
                reason="Original power rail cannot be removed silently; keep coverage entry with exclusion reason.",
                blocking=True))
    for rail in spec.rails:
        if rail.net_name in required and rail.role.strip().upper() not in _POWER_RAIL_ROLES:
            items.append(UnresolvedItem(item_id=f"role:{rail.net_name}",
                field_path=f"spec.rails[{rail.net_name}].role",
                reason=("Included power rail must keep a power role (power/input/output) for "
                        "power-off safety checks; otherwise exclude it with an explicit reason."),
                blocking=True))
        if rail.ground_net is not None and rail.ground_net not in spec.ground_nets:
            items.append(UnresolvedItem(item_id=f"ground:{rail.net_name}",
                field_path=f"spec.rails[{rail.net_name}].ground_net",
                reason=f"Unknown reference ground {rail.ground_net!r}.", blocking=True))
        elif len(spec.ground_nets) > 1 and rail.ground_net is None:
            items.append(UnresolvedItem(item_id=f"ground:{rail.net_name}",
                field_path=f"spec.rails[{rail.net_name}].ground_net",
                reason="Multiple ground nets exist; choose an explicit reference ground.", blocking=True))
        if rail.nominal_voltage_v is None:
            items.append(UnresolvedItem(item_id=f"voltage:{rail.net_name}",
                field_path=f"spec.rails[{rail.net_name}].nominal_voltage_v",
                reason="Nominal voltage requires user input.", blocking=False))
    for entry in coverage:
        if not entry.included and not entry.exclusion_reason.strip():
            items.append(UnresolvedItem(item_id=f"coverage:{entry.net_name}",
                field_path=f"coverage[{entry.net_name}].exclusion_reason",
                reason="Excluded network requires an explanation.", blocking=True))
    return tuple(items)


def apply_spec_edits(doc: SpecDocument, *, spec: BringupSpec,
                     coverage: Sequence[CoverageEntry] | None = None) -> SpecDocument:
    updated_coverage = tuple(doc.coverage if coverage is None else coverage)
    required_nets = doc.required_nets or tuple(entry.net_name for entry in doc.coverage)
    changed = any((spec.board_name != doc.spec.board_name, spec.rails != doc.spec.rails,
                   spec.ground_nets != doc.spec.ground_nets,
                   spec.stages != doc.spec.stages, spec.components != doc.spec.components,
                   updated_coverage != doc.coverage))
    if not changed:
        return doc
    status: SpecStatus = "stale" if doc.status == "confirmed" else doc.status
    return doc.model_copy(update={
        "spec": spec, "coverage": updated_coverage, "required_nets": required_nets,
        "revision": doc.revision + 1,
        "content_hash": compute_spec_content_hash(spec, updated_coverage, required_nets), "status": status,
        "confirmation": None,
        "unresolved_items": _unresolved(spec, updated_coverage, required_nets),
    })


def _coverage_errors(doc: SpecDocument) -> tuple[str, ...]:
    rail_names = {rail.net_name for rail in doc.spec.rails}
    entries = {entry.net_name: entry for entry in doc.coverage}
    errors: list[str] = []
    for name in doc.required_nets:
        if name not in entries:
            errors.append(f"required rail {name!r} was removed from coverage without an exclusion entry")
    for entry in doc.coverage:
        if entry.included and entry.net_name not in rail_names:
            errors.append(f"included network {entry.net_name!r} has no rail")
        elif not entry.included and (not entry.exclusion_reason.strip() or entry.net_name in rail_names):
            errors.append(f"excluded network {entry.net_name!r} has no valid exclusion")
    for name in sorted(rail_names):
        if name not in entries or not entries[name].included:
            errors.append(f"rail {name!r} is not included in coverage")
    required = set(doc.required_nets)
    for rail in doc.spec.rails:
        if rail.net_name in required and rail.role.strip().upper() not in _POWER_RAIL_ROLES:
            errors.append(
                f"included rail {rail.net_name!r} uses non-power role {rail.role!r}, "
                "which skips power-off resistance checks"
            )
    return tuple(errors)


def _ground_errors(spec: BringupSpec) -> tuple[str, ...]:
    errors: list[str] = []
    for rail in spec.rails:
        if rail.ground_net is not None and rail.ground_net not in spec.ground_nets:
            errors.append(
                f"rail {rail.net_name!r} references unknown ground_net {rail.ground_net!r}"
            )
        elif len(spec.ground_nets) > 1 and rail.ground_net is None:
            errors.append(f"rail {rail.net_name!r} needs an explicit valid ground_net")
    return tuple(errors)


def confirm_spec_document(doc: SpecDocument, *, expected_revision: int, expected_snapshot_id: str,
                          acknowledge_defaults: bool = False) -> SpecDocument:
    if doc.revision != expected_revision:
        raise ValueError("SPEC_UNCONFIRMED: revision mismatch")
    if doc.snapshot_id != expected_snapshot_id:
        raise ValueError("SPEC_UNCONFIRMED: snapshot mismatch")
    if acknowledge_defaults is not True:
        raise ValueError("SPEC_UNCONFIRMED: defaults must be acknowledged")
    if compute_spec_content_hash(doc.spec, doc.coverage, doc.required_nets) != doc.content_hash:
        raise ValueError("SPEC_UNCONFIRMED: content hash mismatch")
    coverage_errors = _coverage_errors(doc)
    if coverage_errors:
        raise ValueError("SPEC_COVERAGE_GAP: " + "; ".join(coverage_errors))
    ground_errors = _ground_errors(doc.spec)
    if ground_errors:
        raise ValueError("SPEC_UNCONFIRMED: " + "; ".join(ground_errors))
    confirmation = SpecConfirmation(confirmed_at_utc=datetime.now(timezone.utc).isoformat(),
        confirmed_revision=doc.revision, content_hash=doc.content_hash,
        acknowledged_defaults=acknowledge_defaults)
    return doc.model_copy(update={"status": "confirmed", "confirmation": confirmation})


def validate_confirmed_spec(doc: SpecDocument, ir: CircuitIR) -> tuple[bool, tuple[str, ...]]:
    reasons: list[str] = []
    if doc.snapshot_id != ir.snapshot_id:
        reasons.append("Spec snapshot does not match the current circuit snapshot.")
    if doc.status != "confirmed":
        reasons.append(f"Spec status is {doc.status!r}, not confirmed.")
    confirmation = doc.confirmation
    if confirmation is None:
        reasons.append("Spec has no confirmation record.")
    else:
        if confirmation.confirmed_revision != doc.revision:
            reasons.append("Confirmation revision does not match the spec revision.")
        if confirmation.content_hash != doc.content_hash:
            reasons.append("Confirmation content hash does not match the spec.")
        if not confirmation.acknowledged_defaults:
            reasons.append("Spec default references were not explicitly acknowledged.")
    if compute_spec_content_hash(doc.spec, doc.coverage, doc.required_nets) != doc.content_hash:
        reasons.append("Spec content hash is invalid.")
    coverage_errors = _coverage_errors(doc)
    if coverage_errors:
        reasons.append("SPEC_COVERAGE_GAP: " + "; ".join(coverage_errors))
    ground_errors = _ground_errors(doc.spec)
    if ground_errors:
        reasons.append("SPEC_UNCONFIRMED: " + "; ".join(ground_errors))
    return (not reasons, tuple(reasons))
