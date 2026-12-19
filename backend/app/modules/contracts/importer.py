"""Import an existing contract register from Excel or CSV into one matter (gap C10).

The first row names the columns; names are matched loosely ("End date", "Expiry", "Ends" all mean the end date).
Only a title is required. Each row becomes a signed contract typed in by the importer, so no later reading of a
document overwrites what the firm's own register said. A row whose title is already on the matter's register is
skipped, so the same file can be imported twice safely.
"""

import csv
import io
import re
import uuid
import zipfile
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from xml.etree import ElementTree as ET  # parses a workbook the user uploaded; no DTDs are resolved

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.errors import AppError, Unprocessable
from app.core.models import User
from app.core.security import Principal
from app.modules.contracts import service
from app.modules.contracts.dates import find_dates, notice_period
from app.modules.contracts.models import Contract
from app.modules.contracts.schemas import ContractCreate, ImportOut, ImportRow

MAX_ROWS = 2000
MAX_BYTES = 10 * 1024 * 1024
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"

# column -> the words a header may use for it, first match wins
COLUMNS: dict[str, tuple[str, ...]] = {
    "title": ("title", "contract", "agreement", "name", "document"),
    "counterparty": ("counterparty", "other party", "other side", "vendor", "supplier", "customer"),
    "parties": ("parties", "party"),
    "contract_type": ("type", "kind", "category"),
    "effective_date": ("start", "effective", "commence", "from"),
    "expiry_date": ("end", "expir", "until", "valid till", "to date"),
    "signed_on": ("signed", "executed", "execution"),
    "renewal": ("renew",),
    "notice": ("notice",),
    "amount": ("amount", "contract value (number)", "value (number)"),
    "currency": ("currency",),
    "value": ("value", "price", "fee", "rent", "consideration"),
    "owner": ("owner", "responsible", "managed by", "contact"),
    "department": ("department", "team", "business unit"),
    "term": ("term", "duration", "period"),
    "notes": ("notes", "remarks", "comments"),
}
TYPES = {
    "nda": "nda",
    "non-disclosure": "nda",
    "confidential": "nda",
    "service": "services",
    "msa": "services",
    "consult": "services",
    "employ": "employment",
    "lease": "lease",
    "rent": "lease",
    "licen": "licence",
    "supply": "supply",
    "purchase": "purchase",
    "sale": "purchase",
    "loan": "loan",
    "partner": "partnership",
}
RENEWAL = {
    "auto": "auto",
    "automatic": "auto",
    "option": "option",
    "agreement": "option",
    "no": "none",
    "none": "none",
}


# --------------------------------------------------------------------------- reading the file


def _cell_ref(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref)
    n = 0
    for ch in letters[0] if letters else "A":
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_xlsx(data: bytes) -> list[list[Any]]:
    """The first sheet's rows as lists of strings and numbers. Enough for a register; formulas give their value."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise Unprocessable("That file is not an Excel workbook (.xlsx)") from e
    names = set(z.namelist())
    shared: list[str] = []
    if "xl/sharedStrings.xml" in names:
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))  # noqa: S314
        for si in root.findall("m:si", NS):
            shared.append("".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")))
    book = ET.fromstring(z.read("xl/workbook.xml"))  # noqa: S314
    first = book.find("m:sheets/m:sheet", NS)
    target = "xl/worksheets/sheet1.xml"
    if first is not None and "xl/_rels/workbook.xml.rels" in names:
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))  # noqa: S314
        for r in rels:
            if r.get("Id") == first.get(REL):
                t = r.get("Target", "")
                target = t.lstrip("/") if t.startswith("/") else "xl/" + t
    if target not in names:
        raise Unprocessable("The workbook has no sheet to read")
    sheet = ET.fromstring(z.read(target))  # noqa: S314
    rows: list[list[Any]] = []
    for row in sheet.iter(f"{{{NS['m']}}}row"):
        out: list[Any] = []
        for c in row.findall("m:c", NS):
            i = _cell_ref(c.get("r", "A1"))
            kind, v = c.get("t"), c.find("m:v", NS)
            if kind == "inlineStr":
                value: Any = "".join(t.text or "" for t in c.iter(f"{{{NS['m']}}}t"))
            elif v is None or v.text is None:
                value = None
            elif kind == "s":
                value = shared[int(v.text)] if int(v.text) < len(shared) else ""
            elif kind in ("str", "b", "e"):
                value = v.text
            else:
                try:
                    value = float(v.text)
                except ValueError:
                    value = v.text
            while len(out) < i:
                out.append(None)
            out.append(value)
        rows.append(out)
        if len(rows) > MAX_ROWS + 1:
            break
    return rows


def read_csv(data: bytes) -> list[list[Any]]:
    text = data.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [list(r) for r in csv.reader(io.StringIO(text), dialect)][: MAX_ROWS + 1]


def read_table(filename: str, data: bytes) -> list[list[Any]]:
    if len(data) > MAX_BYTES:
        raise Unprocessable("That file is too large: import at most 10 MB at a time")
    if filename.lower().endswith(".csv"):
        return read_csv(data)
    if filename.lower().endswith((".xlsx", ".xlsm")):
        return read_xlsx(data)
    raise Unprocessable("Import an Excel workbook (.xlsx) or a CSV file")


# --------------------------------------------------------------------------- understanding the columns


def match_columns(header: list[Any]) -> dict[str, int]:
    found: dict[str, int] = {}
    labels = [str(h or "").strip().lower() for h in header]
    for field, words in COLUMNS.items():
        for i, label in enumerate(labels):
            if label and i not in found.values() and any(w in label for w in words):
                found[field] = i
                break
    return found


def _text(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = " ".join(str(v).split())
    return s or None


def _date(v: Any) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, int | float) and 10_000 < v < 80_000:  # an Excel date: days since 30 Dec 1899
        return date(1899, 12, 30) + timedelta(days=int(v))
    s = _text(v) or ""
    iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[ T].*)?", s)
    if iso:
        return date(int(iso[1]), int(iso[2]), int(iso[3]))
    found = find_dates(s)
    if not found:
        raise ValueError(f"'{s}' is not a date")
    return found[0]


def _amount(v: Any) -> Decimal | None:
    if v is None or v == "":
        return None
    s = re.sub(r"[^\d.\-]", "", str(v))
    try:
        return Decimal(s).quantize(Decimal("0.01")) if s else None
    except InvalidOperation as e:
        raise ValueError(f"'{v}' is not an amount") from e


def _type(v: Any) -> str | None:
    s = (_text(v) or "").lower()
    if not s:
        return None
    return next((t for k, t in TYPES.items() if k in s), "other")


def _renewal(v: Any) -> str | None:
    s = (_text(v) or "").lower()
    return next((r for k, r in RENEWAL.items() if k in s), None) if s else None


def row_fields(row: list[Any], cols: dict[str, int], owners: dict[str, uuid.UUID]) -> dict[str, Any]:
    def get(name: str) -> Any:
        i = cols.get(name)
        return row[i] if i is not None and i < len(row) else None

    out: dict[str, Any] = {
        "title": (_text(get("title")) or "")[:300],
        "counterparty": (_text(get("counterparty")) or "")[:300] or None,
        "parties": (_text(get("parties")) or "")[:2000] or None,
        "contract_type": _type(get("contract_type")),
        "effective_date": _date(get("effective_date")),
        "expiry_date": _date(get("expiry_date")),
        "signed_on": _date(get("signed_on")),
        "renewal": _renewal(get("renewal")),
        "value": (_text(get("value")) or "")[:500] or None,
        "amount": _amount(get("amount")),
        "currency": ((_text(get("currency")) or "").upper()[:3] or None),
        "department": (_text(get("department")) or "")[:100] or None,
        "term": (_text(get("term")) or "")[:500] or None,
        "notes": (_text(get("notes")) or "")[:10_000] or None,
    }
    notice = _text(get("notice"))
    if notice:
        period = notice_period(notice if "notice" in notice.lower() else f"{notice} notice")
        if period is None:
            raise ValueError(f"'{notice}' is not a notice period such as 30 days or 3 months")
        out["notice_count"], out["notice_unit"] = period.count, period.unit
    if out["amount"] is None and out["value"] and "amount" not in cols:
        try:
            out["amount"] = _amount(out["value"]) if re.search(r"\d", out["value"]) else None
        except ValueError:
            out["amount"] = None
    if out["amount"] is not None and not out["currency"]:
        out["currency"] = "INR"
    if out["currency"] and not re.fullmatch(r"[A-Z]{3}", out["currency"]):
        raise ValueError(f"'{out['currency']}' is not a currency code such as INR")
    owner = (_text(get("owner")) or "").lower()
    if owner:
        if owner not in owners:
            raise ValueError(f"No one in the firm is called or has the e-mail '{owner}'")
        out["owner_id"] = owners[owner]
    return out


# --------------------------------------------------------------------------- the import


async def import_register(
    db: AsyncSession, p: Principal, matter_id: uuid.UUID, filename: str, data: bytes
) -> ImportOut:
    await service._edit_matter(db, p, matter_id)
    rows = read_table(filename, data)
    rows = [r for r in rows if any(_text(x) for x in r)]
    if not rows:
        raise Unprocessable("The file is empty")
    cols = match_columns(rows[0])
    if "title" not in cols:
        raise Unprocessable("The first row must name the columns, with one called Title or Contract")
    if len(rows) - 1 > MAX_ROWS:
        raise Unprocessable(f"Import at most {MAX_ROWS} contracts at a time")
    owners: dict[str, uuid.UUID] = {}
    for u in (await db.scalars(select(User).where(User.is_active.is_(True), User.role != "client"))).all():
        owners[u.email.lower()] = u.id
        owners.setdefault(u.name.lower(), u.id)
    known = {
        t.lower()
        for t in (
            await db.scalars(
                select(func.lower(Contract.title)).where(
                    Contract.matter_id == matter_id, Contract.deleted_at.is_(None)
                )
            )
        ).all()
    }
    out = ImportOut(added=0, skipped=0, errors=0, rows=[])
    for n, row in enumerate(rows[1:], start=2):
        title = _text(row[cols["title"]]) if cols["title"] < len(row) else None
        try:
            fields = row_fields(row, cols, owners)
            if not fields["title"]:
                raise ValueError("No title")
            if fields["title"].lower() in known:
                out.skipped += 1
                out.rows.append(
                    ImportRow(
                        row=n, title=title, status="skipped", message="Already on this matter's register"
                    )
                )
                continue
            body = ContractCreate(**{k: v for k, v in fields.items() if v is not None})
            async with db.begin_nested():  # one bad row does not undo the others
                detail = await service.create_contract(db, p, matter_id, body)
        except (ValueError, AppError) as e:
            out.errors += 1
            if isinstance(e, ValidationError):
                message = "; ".join(
                    f"{'.'.join(map(str, x['loc'])) or 'row'}: {x['msg']}" for x in e.errors()
                )
            else:
                message = e.detail if isinstance(e, AppError) else str(e).splitlines()[0]
            message = message[:300]
            out.rows.append(ImportRow(row=n, title=title, status="error", message=message))
            continue
        known.add(fields["title"].lower())
        out.added += 1
        out.rows.append(ImportRow(row=n, title=title, status="added", contract_id=detail.id))
    await audit.record(
        db,
        p,
        "contract.import",
        "matter",
        matter_id,
        matter_id,
        {"file": filename[:200], "added": out.added, "skipped": out.skipped, "errors": out.errors},
    )
    return out
