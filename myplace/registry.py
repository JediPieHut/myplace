"""Decode and discover inert plugin manifests. No code or asset loading."""

import json
import logging
import os
from pathlib import Path
import re
import stat

MANIFEST_LIMIT = 64 * 1024
DATA_LIMIT = 1024 * 1024
COMMUNITY_KINDS = {"tracker"}
KINDS = COMMUNITY_KINDS | {"system", "budget", "games", "agents", "todoist", "recipes", "ideas", "research", "media", "listings"}
IDENTIFIER = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.ASCII)
SEMVER = re.compile(
    r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)
FIELDS = {"id", "name", "description", "version", "kind", "api"}
KIND_FIELDS = {"tracker": {"fields", "statuses"}}
TRACKER_TYPES = {"text", "number", "url", "date", "textarea"}
log = logging.getLogger(__name__)


def valid_id(value):
    return isinstance(value, str) and len(value) <= 64 and IDENTIFIER.fullmatch(value) is not None


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def unique_fields(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON field")
        obj[key] = value
    return obj


def decode_object(content):
    try:
        obj = json.loads(content.decode("utf-8"), object_pairs_hook=unique_fields)
        if not isinstance(obj, dict):
            raise ValueError
        # Reject non-finite numbers and lone surrogates, including nested values.
        encode(obj).encode("utf-8")
        return obj
    except (ValueError, RecursionError, OverflowError) as exc:
        raise ValueError("Expected a valid UTF-8 JSON object with unique keys") from exc


def text(value, limit, *, nonempty=True):
    return isinstance(value, str) and len(value) <= limit and (not nonempty or bool(value.strip()))


def validate_tracker(fields, statuses):
    if not isinstance(fields, list) or not 1 <= len(fields) <= 12:
        raise ValueError("A tracker needs 1 to 12 fields")
    keys = set()
    for field in fields:
        if not isinstance(field, dict) or field.keys() != {"key", "label", "type"}:
            raise ValueError("Tracker fields need exactly a key, label and type")
        key, field_type = field["key"], field["type"]
        if not valid_id(key) or key == "constructor" or key in keys:
            raise ValueError("Tracker field keys must be valid and unique")
        if not text(field["label"], 120) or not isinstance(field_type, str) or field_type not in TRACKER_TYPES:
            raise ValueError("Invalid tracker field label or type")
        keys.add(key)
    if fields[0]["key"] != "title" or fields[0]["type"] != "text":
        raise ValueError('The first tracker field must be "title" with type "text"')

    if not isinstance(statuses, list) or not 1 <= len(statuses) <= 12:
        raise ValueError("A tracker needs 1 to 12 statuses")
    if (any(not text(status, 60) or status != status.strip() for status in statuses)
            or len(set(statuses)) != len(statuses)):
        raise ValueError("Tracker statuses must be unique, nonblank and at most 60 characters, with no surrounding whitespace")


def validate_manifest(manifest, *, community=False, expected_id=None):
    kind = manifest.get("kind")
    kinds = COMMUNITY_KINDS if community else KINDS
    if not isinstance(kind, str) or kind not in kinds:
        raise ValueError("Unsupported plugin kind")
    allowed = FIELDS | KIND_FIELDS.get(kind, set())
    if manifest.keys() != allowed:
        raise ValueError("Manifest has missing or unsupported fields")
    key = manifest["id"]
    if not valid_id(key) or (expected_id is not None and key != expected_id):
        raise ValueError("Invalid plugin ID")
    if type(manifest["api"]) is not int or manifest["api"] != 1:
        raise ValueError("Unsupported plugin API version")
    version = manifest["version"]
    match = SEMVER.fullmatch(version) if text(version, 80) else None
    if match is None or any(len(part) > 1 and part.startswith("0") and part.isdigit()
                            for part in (match.group(4) or "").split(".")):
        raise ValueError("Expected a semantic version")
    if not text(manifest["name"], 100) or not text(manifest["description"], 1000, nonempty=False):
        raise ValueError("Invalid name or description")
    if kind == "tracker":
        validate_tracker(manifest["fields"], manifest["statuses"])
    return manifest


def disk_catalog(root: Path):
    catalog = {}
    try:
        entries = list(root.iterdir())
    except FileNotFoundError:
        return catalog
    for entry in entries:
        key = entry.name
        if not valid_id(key) or entry.is_symlink() or not entry.is_dir():
            continue
        try:
            # Anchor the read to the real plugin directory. Reject symlinks and
            # devices/FIFOs even if the local catalog changes during discovery.
            parent = os.open(entry, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fd = os.open("manifest.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                with os.fdopen(fd, "rb") as source:
                    if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                        raise ValueError("Manifest is not a regular file")
                    body = source.read(MANIFEST_LIMIT + 1)
                    if len(body) > MANIFEST_LIMIT:
                        raise ValueError("Manifest is too large")
            finally:
                os.close(parent)
            catalog[key] = validate_manifest(decode_object(body), expected_id=key)
        except (OSError, ValueError):
            log.warning("Ignoring invalid manifest for %s", key)
    return catalog