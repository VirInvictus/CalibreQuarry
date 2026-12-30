"""Read-only checks shared by EPUB inspection and metadata mutation."""

from pathlib import Path
import lzma
import posixpath
import stat
from urllib.parse import unquote, urlsplit
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
import zlib


MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_ENTRY_BYTES = 128 * 1024 * 1024
MAX_XML_BYTES = 8 * 1024 * 1024
MAX_MEMBERS = 20_000
ZIP_ENCRYPTED = 1

CONTAINER_PATH = "META-INF/container.xml"
ENCRYPTION_PATH = "META-INF/encryption.xml"
SIGNATURES_PATH = "META-INF/signatures.xml"


class EpubInspectionError(ValueError):
    """A diagnostic with a stable reason for a refused EPUB operation."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


def _archive_path(path: str, *, base: str = "") -> str:
    if not path or path.startswith("/") or "\\" in path or "\0" in path:
        raise EpubInspectionError(
            "invalid_path", f"invalid EPUB resource path: {path!r}"
        )
    parts = base.split("/") if base else []
    for part in path.split("/"):
        if part == "..":
            if not parts:
                raise EpubInspectionError(
                    "invalid_path", f"path leaves the EPUB: {path!r}"
                )
            parts.pop()
        elif part and part != ".":
            parts.append(part)
    if not parts:
        raise EpubInspectionError("invalid_path", f"no EPUB resource at {path!r}")
    return unicodedata.normalize("NFC", "/".join(parts))


def resource_path(uri: str, *, base: str = "") -> str:
    """Resolve a local package reference without accepting external URLs."""
    url = urlsplit(uri)
    if url.scheme or url.netloc or url.query or url.fragment:
        raise EpubInspectionError(
            "invalid_path", f"unsupported EPUB resource URI: {uri!r}"
        )
    return _archive_path(unquote(url.path, errors="strict"), base=base)


def open_archive(path: Path) -> zipfile.ZipFile:
    if path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise EpubInspectionError(
            "archive_limit", "EPUB exceeds the archive size limit"
        )
    return zipfile.ZipFile(path, "r", strict_timestamps=False)


def archive_members(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    """Return unambiguous normalized names and bound the size of a rewrite."""
    infos = archive.infolist()
    if len(infos) > MAX_MEMBERS:
        raise EpubInspectionError(
            "archive_limit", "EPUB exceeds the member count limit"
        )
    if sum(info.file_size for info in infos) > MAX_ARCHIVE_BYTES:
        raise EpubInspectionError(
            "archive_limit", "EPUB exceeds the uncompressed size limit"
        )
    members = {}
    comparison_names = set()
    for info in infos:
        if info.file_size > MAX_ENTRY_BYTES:
            raise EpubInspectionError(
                "archive_limit", f"EPUB member is too large: {info.filename!r}"
            )
        raw = info.orig_filename
        name = _archive_path(raw)
        if name != unicodedata.normalize("NFC", raw.removesuffix("/")):
            raise EpubInspectionError(
                "invalid_path", f"noncanonical EPUB member: {raw!r}"
            )
        if info.compress_type not in (
            zipfile.ZIP_STORED,
            zipfile.ZIP_DEFLATED,
        ) or stat.S_ISLNK(info.external_attr >> 16):
            raise EpubInspectionError(
                "unsupported_member", f"unsupported EPUB member: {raw!r}"
            )
        # Compare URL spellings too. Keep literal member names for lookup, so
        # a reference is decoded once rather than repeatedly through aliases.
        equivalent = _archive_path(unquote(info.orig_filename, errors="strict"))
        if name in members or equivalent in comparison_names:
            raise EpubInspectionError(
                "duplicate_member", f"ambiguous EPUB member: {info.filename!r}"
            )
        members[name] = info
        comparison_names.add(equivalent)
    return members


def read_xml(archive: zipfile.ZipFile, member: zipfile.ZipInfo) -> bytes:
    if member.is_dir() or member.file_size > MAX_XML_BYTES:
        raise EpubInspectionError(
            "xml_limit", f"unsupported EPUB XML member: {member.filename!r}"
        )
    # The declared size is only a claim, so the read itself stops at the limit
    # (#502).
    with archive.open(member) as stream:
        data = stream.read(MAX_XML_BYTES + 1)
    if len(data) > MAX_XML_BYTES:
        raise EpubInspectionError(
            "xml_limit", f"unsupported EPUB XML member: {member.filename!r}"
        )
    return data


def read_member(
    archive: zipfile.ZipFile, name: str, *, limit: int | None = None
) -> bytes:
    """One member's bytes, at most ``limit`` of them (the XML limit by
    default). Whatever makes it unreadable is an EpubInspectionError."""
    limit = MAX_XML_BYTES if limit is None else limit
    data = b""
    try:
        info = archive.getinfo(name)
        if info.file_size <= limit:
            with archive.open(info) as stream:
                data = stream.read(limit + 1)
    except KeyError:
        raise EpubInspectionError("missing_member", "absent from the archive") from None
    except (
        OSError,
        EOFError,
        RuntimeError,  # an encrypted member
        ValueError,
        zipfile.BadZipFile,
        zlib.error,
        lzma.LZMAError,
    ) as exc:
        raise EpubInspectionError(
            "unreadable_member", f"can't be read: {exc or type(exc).__name__}"
        ) from exc
    if info.file_size > limit or len(data) > limit:
        raise EpubInspectionError("member_limit", f"is over the {limit}-byte limit")
    return data


def parse_xml(data: bytes) -> ET.Element:
    """Parsed XML, or an EpubInspectionError that says what is malformed."""
    try:
        return ET.fromstring(data)
    except (ET.ParseError, LookupError, ValueError) as exc:
        raise EpubInspectionError("malformed_xml", str(exc)) from exc


def declared_package(archive: zipfile.ZipFile) -> str:
    """The name of the package document a reader should open.

    ``package_member`` guards writes and refuses anything ambiguous. This one
    serves the read-only reports, which can still say something useful about an
    imperfect book: it takes the first declared rootfile, whatever else is
    declared, and decodes the path only when no member has it as written."""
    root = parse_xml(read_member(archive, CONTAINER_PATH))
    for element in root.iter():
        name = element.get("full-path")
        if name and element.tag.rsplit("}", 1)[-1] == "rootfile":
            members = archive.namelist()
            decoded = unquote(name)
            return decoded if name not in members and decoded in members else name
    raise EpubInspectionError("missing_package", "no rootfile entry")


def read_package(archive: zipfile.ZipFile) -> tuple[str, ET.Element]:
    """The declared package document's name and its parsed XML."""
    name = declared_package(archive)
    return name, parse_xml(read_member(archive, name))


def member_name(href: str, base: str) -> str:
    """The archive name a package document's href points at, or "": without its
    fragment, percent-decoded, resolved against the ``base`` folder."""
    rel = unquote(href.partition("#")[0].strip())
    if not rel:
        return ""
    return posixpath.normpath(posixpath.join(base, rel)).lstrip("/")


def package_member(
    archive: zipfile.ZipFile, members: dict[str, zipfile.ZipInfo]
) -> zipfile.ZipInfo:
    container = members.get(CONTAINER_PATH)
    if container is None:
        raise EpubInspectionError("missing_container", "EPUB has no container.xml")
    try:
        root = ET.fromstring(read_xml(archive, container))
    except (ET.ParseError, LookupError, ValueError) as exc:
        # LookupError: an XML declaration naming an encoding the parser
        # does not know (#527) — the same triple parse_xml already maps.
        raise EpubInspectionError(
            "invalid_container", f"malformed container.xml: {exc}"
        ) from exc
    rootfiles = root.findall("./{*}rootfiles/{*}rootfile")
    if root.tag.rsplit("}", 1)[-1] != "container" or not rootfiles:
        raise EpubInspectionError("missing_package", "EPUB has no declared package")
    if len(rootfiles) != 1:
        raise EpubInspectionError(
            "multiple_packages", "EPUB declares multiple packages"
        )
    declared = rootfiles[0]
    media_type = declared.get("media-type", "application/oebps-package+xml")
    name = resource_path(declared.get("full-path", ""))
    member = members.get(name)
    if (
        media_type != "application/oebps-package+xml"
        or member is None
        or member.is_dir()
    ):
        raise EpubInspectionError("invalid_package", f"unusable EPUB package: {name!r}")
    return member


def refuse_protected_members(members: dict[str, zipfile.ZipInfo]) -> None:
    """Refuse protected resources before invoking an EPUB metadata writer."""
    if any(info.flag_bits & ZIP_ENCRYPTED for info in members.values()):
        raise EpubInspectionError(
            "zip_encryption", "EPUB contains ZIP-encrypted members"
        )
    for name in members:
        folded = name.casefold()
        if folded == SIGNATURES_PATH.casefold():
            raise EpubInspectionError("signed_epub", "EPUB declares signed resources")
        if folded == ENCRYPTION_PATH.casefold():
            raise EpubInspectionError(
                "protected_resources",
                "EPUB declares protected resources; its publication identifier is preserved",
            )
        if folded.startswith("meta-inf/") and folded.endswith(
            ("rights.xml", "sinf.xml")
        ):
            raise EpubInspectionError("rights_metadata", "EPUB carries rights metadata")


def inspect_metadata_edit(path: Path) -> EpubInspectionError | None:
    """Return why a metadata edit must be held, or None for ordinary EPUBs."""
    try:
        with open_archive(path) as archive:
            members = archive_members(archive)
            refuse_protected_members(members)
            opf = package_member(archive, members)
            if (
                ET.fromstring(read_xml(archive, opf)).tag.rsplit("}", 1)[-1]
                != "package"
            ):
                raise EpubInspectionError(
                    "invalid_package", "EPUB rootfile is not a package"
                )
    except EpubInspectionError as exc:
        return exc
    except (
        OSError,
        ValueError,
        ET.ParseError,
        LookupError,
        RuntimeError,
        NotImplementedError,
        EOFError,
        zipfile.BadZipFile,
        zlib.error,
    ) as exc:
        return EpubInspectionError("unreadable_epub", f"cannot inspect EPUB: {exc}")
    return None
