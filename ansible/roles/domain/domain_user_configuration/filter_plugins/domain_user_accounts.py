"""Generate stable, collision-safe identities for managed domain users."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from ansible.errors import AnsibleFilterError


MAX_SAM_ACCOUNT_NAME_LENGTH = 20
MAX_COMMON_NAME_LENGTH = 64
_SAM_ACCOUNT_NAME_PATTERN = re.compile(r"^[a-zA-Z0-9._-]+$")
_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+$")


def _text(value: Any, label: str, *, required: bool = True) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise AnsibleFilterError(f"{label} must be a string.")
    value = value.strip()
    if required and not value:
        raise AnsibleFilterError(f"{label} must not be empty.")
    return value


def _ascii_token(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    ascii_value = normalized.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", ascii_value.casefold())


def _attribute(obj: Mapping[str, Any], name: str) -> Any:
    wanted = name.casefold()
    for key, value in obj.items():
        if str(key).casefold() == wanted:
            return value
    return None


def _collect_objects(value: Any) -> list[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        if "objects" in value:
            return _collect_objects(value["objects"])
        if any(
            str(key).casefold() in {"name", "distinguishedname", "objectguid"}
            or str(key).casefold()
            in {
                "samaccountname",
                "userprincipalname",
                "givenname",
                "sn",
            }
            for key in value
        ):
            return [value]
        return []
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        collected: list[Mapping[str, Any]] = []
        for item in value:
            collected.extend(_collect_objects(item))
        return collected
    return []


def _dn_parts(value: str) -> tuple[str, ...]:
    parts: list[str] = []
    current: list[str] = []
    escaped = False
    for character in value:
        if escaped:
            current.append(character)
            escaped = False
        elif character == "\\":
            current.append(character)
            escaped = True
        elif character == ",":
            parts.append("".join(current).strip().casefold())
            current = []
        else:
            current.append(character)
    if current:
        parts.append("".join(current).strip().casefold())
    return tuple(parts)


def _matches_person(existing: Mapping[str, Any], record: Mapping[str, Any]) -> bool:
    for existing_field, user_field in (("givenName", "firstname"), ("sn", "surname")):
        existing_value = _attribute(existing, existing_field)
        if not existing_value or str(existing_value).strip().casefold() != record[user_field].casefold():
            return False
    return True


def _record_sort_key(record: Mapping[str, Any]) -> tuple[str, ...]:
    return (
        record["preferred_sam"].casefold(),
        record["base_sam"],
        record["disambiguator"],
        record["path_key"],
        record["common_name"].casefold(),
        record["requested_upn"].casefold(),
    )


def _sam_with_numeric_suffix(base: str, suffix: int) -> str:
    suffix_text = str(suffix)
    if len(suffix_text) >= MAX_SAM_ACCOUNT_NAME_LENGTH:
        raise AnsibleFilterError("Unable to create a unique sAMAccountName within 20 characters.")
    return base[: MAX_SAM_ACCOUNT_NAME_LENGTH - len(suffix_text)] + suffix_text


def _bounded_common_name(base: str, suffix: str) -> str:
    available = MAX_COMMON_NAME_LENGTH - len(suffix)
    if available < 1:
        raise AnsibleFilterError("Unable to create a unique AD name within 64 characters.")
    return base[:available].rstrip() + suffix


def generate_domain_user_accounts(
    users: Any,
    domain_name: Any,
    existing_users: Any = None,
    existing_containers: Any = None,
) -> list[dict[str, Any]]:
    """Return user records with deterministic SAM, UPN, email, and unique AD names."""
    if not isinstance(users, list):
        raise AnsibleFilterError("domain_user_account_list must be a list.")

    domain = _text(domain_name, "domain_name")
    if "@" in domain or any(character.isspace() for character in domain):
        raise AnsibleFilterError("domain_name must be a DNS suffix, not a UPN.")

    existing_user_objects = _collect_objects(existing_users)
    existing_container_objects = _collect_objects(existing_containers)

    records: list[dict[str, Any]] = []
    explicit_upns: set[str] = set()
    for index, user in enumerate(users):
        if not isinstance(user, Mapping):
            raise AnsibleFilterError(f"Domain user entry {index + 1} must be a mapping.")

        firstname = _text(user.get("firstname"), f"Domain user entry {index + 1} firstname")
        surname = _text(user.get("surname"), f"Domain user entry {index + 1} surname")
        path = _text(user.get("path"), f"Domain user entry {index + 1} path")
        base_sam = _ascii_token(firstname[0] + surname)
        if not base_sam:
            raise AnsibleFilterError(
                f"Domain user entry {index + 1} needs an ASCII letter or digit "
                "in the first-name initial or surname to generate a username."
            )

        raw_disambiguator_value = user.get("username_disambiguator")
        if isinstance(raw_disambiguator_value, int) and not isinstance(
            raw_disambiguator_value, bool
        ):
            raw_disambiguator_value = str(raw_disambiguator_value)
        raw_disambiguator = _text(
            raw_disambiguator_value,
            f"Domain user entry {index + 1} username_disambiguator",
            required=False,
        )
        disambiguator = _ascii_token(raw_disambiguator)
        if raw_disambiguator and not disambiguator:
            raise AnsibleFilterError(
                f"Domain user entry {index + 1} username_disambiguator must contain "
                "at least one ASCII letter or digit."
            )
        if len(disambiguator) >= MAX_SAM_ACCOUNT_NAME_LENGTH:
            raise AnsibleFilterError(
                f"Domain user entry {index + 1} username_disambiguator is too long."
            )

        raw_sam = _text(
            user.get("sam_account_name"),
            f"Domain user entry {index + 1} sam_account_name",
            required=False,
        )
        if raw_sam and (
            len(raw_sam) > MAX_SAM_ACCOUNT_NAME_LENGTH
            or not _SAM_ACCOUNT_NAME_PATTERN.fullmatch(raw_sam)
        ):
            raise AnsibleFilterError(
                f"Domain user entry {index + 1} sam_account_name must be 1-20 "
                "letters, digits, periods, underscores, or hyphens."
            )
        if raw_sam and disambiguator:
            raise AnsibleFilterError(
                f"Domain user entry {index + 1} cannot set both sam_account_name "
                "and username_disambiguator."
            )

        explicit_upn = _text(
            user.get("upn"),
            f"Domain user entry {index + 1} upn",
            required=False,
        )
        if explicit_upn and not _EMAIL_PATTERN.fullmatch(explicit_upn):
            raise AnsibleFilterError(
                f"Domain user entry {index + 1} upn must have the form name@domain."
            )
        if explicit_upn:
            upn_key = explicit_upn.casefold()
            if upn_key in explicit_upns:
                raise AnsibleFilterError(f"Duplicate UPN in domain_user_account_list: {explicit_upn}")
            explicit_upns.add(upn_key)

        state = str(user.get("state", "present")).casefold()
        if state not in {"present", "absent"}:
            raise AnsibleFilterError(
                f"Domain user entry {index + 1} state must be 'present' or 'absent'."
            )
        enabled = user.get("enabled", True)
        if not isinstance(enabled, bool):
            raise AnsibleFilterError(f"Domain user entry {index + 1} enabled must be boolean.")
        password_never_expires = user.get("password_never_expires", False)
        if not isinstance(password_never_expires, bool):
            raise AnsibleFilterError(
                f"Domain user entry {index + 1} password_never_expires must be boolean."
            )

        display_name = _text(
            user.get("display_name"),
            f"Domain user entry {index + 1} display_name",
            required=False,
        ) or f"{firstname} {surname}"
        common_name = _text(
            user.get("name"),
            f"Domain user entry {index + 1} name",
            required=False,
        ) or display_name
        if len(common_name) > MAX_COMMON_NAME_LENGTH and not (
            raw_sam or disambiguator
        ):
            raise AnsibleFilterError(
                f"Domain user entry {index + 1} name exceeds the 64-character AD limit."
            )

        email = _text(
            user.get("email"),
            f"Domain user entry {index + 1} email",
            required=False,
        )
        if email and not _EMAIL_PATTERN.fullmatch(email):
            raise AnsibleFilterError(
                f"Domain user entry {index + 1} email must have the form name@domain."
            )

        preferred_sam = raw_sam.lower() if raw_sam else (
            base_sam[: MAX_SAM_ACCOUNT_NAME_LENGTH - len(disambiguator)] + disambiguator
        )
        records.append(
            {
                "index": index,
                "source": dict(user),
                "firstname": firstname,
                "surname": surname,
                "path": path,
                "path_key": ",".join(part.strip().casefold() for part in path.split(",")),
                "base_sam": base_sam,
                "disambiguator": disambiguator,
                "explicit_sam": raw_sam.lower() if raw_sam else "",
                "explicit_upn": explicit_upn,
                "requested_upn": explicit_upn,
                "preferred_sam": preferred_sam,
                "common_name": common_name,
                "display_name": display_name,
                "email": email,
                "state": state,
                "enabled": enabled,
            }
        )

    base_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        base_groups[record["base_sam"]].append(record)
    for base, group in base_groups.items():
        if len(group) < 2:
            continue
        stable_keys = [
            record["explicit_sam"] or record["disambiguator"]
            for record in group
        ]
        if len(set(stable_keys)) != len(stable_keys):
            raise AnsibleFilterError(
                f"Users generate the same username base '{base}'. Add a distinct "
                "username_disambiguator to each colliding user (leave one empty to "
                "keep the unsuffixed username), or provide unique sam_account_name values."
            )

    existing_by_upn: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    existing_by_sam: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for existing in existing_user_objects:
        upn = _attribute(existing, "userPrincipalName")
        sam = _attribute(existing, "sAMAccountName")
        if isinstance(upn, str) and upn.strip():
            existing_by_upn[upn.strip().casefold()].append(existing)
        if isinstance(sam, str) and sam.strip():
            existing_by_sam[sam.strip().casefold()].append(existing)

    preferred_owners: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        preferred_owners[record["preferred_sam"].casefold()].append(record)
    preferred_winners: dict[str, int] = {}
    for sam_key, owners in preferred_owners.items():
        fixed = [record for record in owners if record["explicit_sam"] or record["disambiguator"]]
        if len(fixed) > 1:
            raise AnsibleFilterError(
                f"Multiple domain users request the same sAMAccountName '{sam_key}'."
            )
        winner = fixed[0] if fixed else min(owners, key=_record_sort_key)
        preferred_winners[sam_key] = winner["index"]

    def candidate_conflict(record: Mapping[str, Any], sam: str, upn: str) -> str | None:
        sam_key = sam.casefold()
        upn_key = upn.casefold()
        for existing in existing_by_upn.get(upn_key, []):
            if not _matches_person(existing, record):
                return f"UPN '{upn}' belongs to a different existing AD user."
        for existing in existing_by_sam.get(sam_key, []):
            existing_upn = _attribute(existing, "userPrincipalName")
            same_target = (
                isinstance(existing_upn, str)
                and existing_upn.strip().casefold() == upn_key
                and _matches_person(existing, record)
            )
            if not same_target:
                return f"sAMAccountName '{sam}' is already used in Active Directory."
        return None

    assigned_sams: dict[int, str] = {}
    assigned_upns: dict[int, str] = {}
    used_sams: set[str] = set()
    used_upns: set[str] = set()

    def assign_sam(record: dict[str, Any], sam: str) -> None:
        upn = record["explicit_upn"] or f"{sam}@{domain}"
        conflict = candidate_conflict(record, sam, upn)
        if conflict:
            raise AnsibleFilterError(
                f"Cannot assign '{sam}' to '{record['common_name']}': {conflict} "
                "Choose a different username_disambiguator or sAMAccountName."
            )
        sam_key = sam.casefold()
        upn_key = upn.casefold()
        if sam_key in used_sams:
            raise AnsibleFilterError(f"Duplicate generated sAMAccountName: {sam}")
        if upn_key in used_upns:
            raise AnsibleFilterError(f"Duplicate generated UPN: {upn}")
        assigned_sams[record["index"]] = sam
        assigned_upns[record["index"]] = upn
        used_sams.add(sam_key)
        used_upns.add(upn_key)

    fixed_records = sorted(
        (record for record in records if record["explicit_sam"] or record["disambiguator"]),
        key=_record_sort_key,
    )
    for record in fixed_records:
        assign_sam(record, record["preferred_sam"])

    auto_records = sorted(
        (record for record in records if not record["explicit_sam"] and not record["disambiguator"]),
        key=_record_sort_key,
    )
    max_attempts = len(existing_user_objects) + len(records) + 2
    for record in auto_records:
        preferred = record["preferred_sam"]
        preferred_owner = preferred_winners[preferred.casefold()]
        candidates = [preferred]
        if preferred_owner != record["index"] or preferred.casefold() in used_sams:
            candidates = []
        candidates.extend(
            _sam_with_numeric_suffix(record["base_sam"], suffix)
            for suffix in range(2, max_attempts + 1)
        )
        assigned = False
        for candidate in candidates:
            candidate_key = candidate.casefold()
            if candidate_key in used_sams:
                continue
            owner_index = preferred_winners.get(candidate_key)
            if owner_index is not None and owner_index != record["index"]:
                continue
            upn = record["explicit_upn"] or f"{candidate}@{domain}"
            if candidate_conflict(record, candidate, upn):
                continue
            assign_sam(record, candidate)
            assigned = True
            break
        if not assigned:
            raise AnsibleFilterError(
                f"Unable to generate a unique sAMAccountName for '{record['common_name']}'."
            )

    upn_owners: dict[str, int] = {}
    for record in records:
        upn_key = assigned_upns[record["index"]].casefold()
        if upn_key in upn_owners:
            raise AnsibleFilterError(
                f"Multiple domain users resolve to UPN '{assigned_upns[record['index']]}'."
            )
        upn_owners[upn_key] = record["index"]
        if record["state"] == "present" and record["enabled"] and not record["source"].get(
            "password"
        ):
            existing_targets = existing_by_upn.get(upn_key, [])
            if not any(_matches_person(existing, record) for existing in existing_targets):
                raise AnsibleFilterError(
                    f"New enabled user '{record['common_name']}' requires a password."
                )

    common_name_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        common_name_groups[
            (record["path_key"], record["common_name"].casefold())
        ].append(record)

    container_objects_by_path: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for existing in existing_container_objects:
        distinguished_name = _attribute(existing, "distinguishedName")
        if not isinstance(distinguished_name, str):
            continue
        dn_parts = _dn_parts(distinguished_name)
        for record in records:
            path_parts = _dn_parts(record["path"])
            if len(dn_parts) > len(path_parts) and dn_parts[-len(path_parts) :] == path_parts:
                container_objects_by_path[record["path_key"]].append(existing)
                break

    assigned_names: dict[int, str] = {}
    used_names: dict[str, set[str]] = defaultdict(set)
    for record in sorted(records, key=lambda value: (
        value["path_key"], value["common_name"].casefold(), assigned_sams[value["index"]].casefold()
    )):
        sam = assigned_sams[record["index"]]
        duplicate_name = len(
            common_name_groups[(record["path_key"], record["common_name"].casefold())]
        ) > 1
        path_used = used_names[record["path_key"]]

        def name_conflicts(candidate: str) -> bool:
            candidate_key = candidate.casefold()
            if candidate_key in path_used:
                return True
            for existing in container_objects_by_path.get(record["path_key"], []):
                existing_name = _attribute(existing, "name")
                if (
                    not isinstance(existing_name, str)
                    or existing_name.casefold() != candidate_key
                ):
                    continue
                existing_upn = _attribute(existing, "userPrincipalName")
                if (
                    isinstance(existing_upn, str)
                    and existing_upn.strip().casefold()
                    == assigned_upns[record["index"]].casefold()
                    and _matches_person(existing, record)
                ):
                    continue
                return True
            return False

        if duplicate_name:
            candidate_name = _bounded_common_name(record["common_name"], f" ({sam})")
            suffix_number = 2
        else:
            candidate_name = record["common_name"]
            suffix_number = 1

        if len(candidate_name) > MAX_COMMON_NAME_LENGTH:
            raise AnsibleFilterError(
                f"Generated AD name for '{record['common_name']}' exceeds 64 characters."
            )

        while name_conflicts(candidate_name):
            suffix = (
                f" ({sam})"
                if suffix_number == 1
                else f" ({sam}-{suffix_number})"
            )
            candidate_name = _bounded_common_name(record["common_name"], suffix)
            suffix_number += 1
            if suffix_number > len(existing_container_objects) + len(records) + 2:
                raise AnsibleFilterError(
                    f"Unable to generate a unique AD name for '{record['common_name']}'."
                )

        assigned_names[record["index"]] = candidate_name
        path_used.add(candidate_name.casefold())

    results: list[dict[str, Any]] = []
    for record in records:
        user = dict(record["source"])
        sam = assigned_sams[record["index"]]
        upn = assigned_upns[record["index"]]
        user.update(
            {
                "name": assigned_names[record["index"]],
                "display_name": record["display_name"],
                "sam_account_name": sam,
                "upn": upn,
                "identity": upn,
                "email": record["email"] or f"{sam}@{domain}",
                "path": record["path"],
                "state": record["state"],
                "enabled": record["enabled"],
                "password_never_expires": record["source"].get(
                    "password_never_expires", False
                ),
            }
        )
        results.append(user)

    return results


class FilterModule:
    def filters(self) -> dict[str, Any]:
        return {
            "generate_domain_user_accounts": generate_domain_user_accounts,
        }
