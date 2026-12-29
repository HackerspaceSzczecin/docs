"""Generate the minutes of a meeting that admits new members, from a TOML spec.

Be aware that this script is not ready for non-binary forms for roles,
if need arises please commit an expansion of the language logic.

One spec describes one meeting (one date): who attended, who chaired, and one
or more candidates, each admitted by their own resolution. The output follows
the layout of ``uchwalone/2026-10-12/README.md`` and is meant as a starting
point: edit the generated Markdown by hand where the meeting needs it.

People are identified by Discord handles (usernames), never display names.
See ``tools/simple-protocol/example.toml`` for the spec format.
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
UCHWALONE = REPO_ROOT / "uchwalone"
INDEX = UCHWALONE / "README.md"

ASSOCIATION = 'Stowarzyszenia Zwykłego "Hackerspace Szczecin"'
SIGNATURE_LINE = "……………………………………………………………………………"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif"}

MONTHS = [
    "stycznia",
    "lutego",
    "marca",
    "kwietnia",
    "maja",
    "czerwca",
    "lipca",
    "sierpnia",
    "września",
    "października",
    "listopada",
    "grudnia",
]

# Discord usernames: 2-32 chars of lowercase letters, digits, "_" and ".".
# Display names ("Jan K", "Aaron") fail this, which is the point.
HANDLE_RE = re.compile(r"^(?!.*\.\.)[a-z0-9_.]{2,32}$")
RESOLUTION_RE = re.compile(r"^## Uchwała nr (\d+)\b", re.MULTILINE)

TOP_KEYS = {"date", "time", "place", "voting", "attendees", "chair", "secretary"}
TOP_KEYS |= {"candidate", "attachments"}
PERSON_KEYS = {"handle", "name", "title", "role"}
CANDIDATE_KEYS = {"handle", "admitted", "resolution", "votes"}
VOTE_KEYS = {"for", "against", "abstain"}

CHAIR_TITLES = {"Przewodniczący": False, "Przewodnicząca": True}  # -> feminine
SECRETARY_TITLES = {"Protokolant": False, "Protokolantka": True}
ADMITTED = {"przyjęty", "przyjęta"}


class SpecError(Exception):
    """The spec is incomplete or inconsistent; the message says where."""


# --------------------------------------------------------------------------- #
# Polish
# --------------------------------------------------------------------------- #


def polish_date(value: dt.date) -> str:
    return f"{value.day} {MONTHS[value.month - 1]} {value.year} r."


def plural(n: int, one: str, few: str, many: str) -> str:
    """Pick the Polish form for n: 1 -> one, 2-4 (not 12-14) -> few, else many."""
    if n == 1:
        return one
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return few
    return many


def glosy(n: int) -> str:
    return f"{n} {plural(n, 'głos', 'głosy', 'głosów')}"


def non_voters_sentence(n: int) -> str:
    noun = plural(n, "osoba", "osoby", "osób")
    verb = plural(n, "nie wzięła", "nie wzięły", "nie wzięło")
    return f"{n} {noun} spośród obecnych {verb} udziału w głosowaniu."


# --------------------------------------------------------------------------- #
# Spec
# --------------------------------------------------------------------------- #


@dataclass
class Person:
    handle: str
    name: str
    feminine: bool
    role: str | None


@dataclass
class Candidate:
    handle: str
    admitted: str
    resolution: int
    za: int
    przeciw: int
    wstrzymujace: int


@dataclass
class Meeting:
    date: dt.date
    time: str | None
    place: str
    voting: str | None
    attendees: list[str]
    chair: Person
    secretary: Person | None  # None: the chair also takes the minutes
    candidates: list[Candidate]
    attachments: list[str]


def check_keys(table: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(table) - allowed)
    if not unknown:
        return
    message = f"{where}: nieznane klucze {unknown}; dozwolone {sorted(allowed)}"
    if where != "spec" and set(unknown) & TOP_KEYS:
        message += (
            " (w TOML klucze zapisane po nagłówku [tabeli] należą do niej: "
            "przenieś je nad pierwszą tabelę)"
        )
    raise SpecError(message)


def require(table: dict[str, Any], key: str, kind: type, where: str) -> Any:
    if key not in table:
        raise SpecError(f"{where}: brak klucza '{key}'")
    value = table[key]
    if not isinstance(value, kind) or isinstance(value, bool) and kind is int:
        raise SpecError(f"{where}.{key}: oczekiwano {kind.__name__}, jest {value!r}")
    return value


def handle(raw: Any, where: str, warnings: list[str]) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise SpecError(f"{where}: pusty handle")
    value = raw.strip().removeprefix("@")
    if not HANDLE_RE.match(value):
        warnings.append(
            f"{where}: {value!r} nie wygląda na handle Discorda "
            "(małe litery, cyfry, '_', '.') - czy to nie nazwa wyświetlana?"
        )
    return value


def person(raw: Any, titles: dict[str, bool], where: str, w: list[str]) -> Person:
    if not isinstance(raw, dict):
        raise SpecError(f"{where}: oczekiwano tabeli [{where}]")
    check_keys(raw, PERSON_KEYS, where)
    title = require(raw, "title", str, where)
    if title not in titles:
        raise SpecError(f"{where}.title: jedno z {sorted(titles)}")
    role = raw.get("role")
    if role is not None and not isinstance(role, str):
        raise SpecError(f"{where}.role: oczekiwano tekstu")
    return Person(
        handle=handle(require(raw, "handle", str, where), f"{where}.handle", w),
        name=require(raw, "name", str, where).strip(),
        feminine=titles[title],
        role=role.strip() if role else None,
    )


def candidate(raw: Any, attendees: int, where: str, w: list[str]) -> Candidate:
    if not isinstance(raw, dict):
        raise SpecError(f"{where}: oczekiwano tabeli [[candidate]]")
    check_keys(raw, CANDIDATE_KEYS, where)
    admitted = require(raw, "admitted", str, where)
    if admitted not in ADMITTED:
        raise SpecError(f"{where}.admitted: jedno z {sorted(ADMITTED)}")
    number = require(raw, "resolution", int, where)
    if number < 1:
        raise SpecError(f"{where}.resolution: numer musi być dodatni")
    votes = require(raw, "votes", dict, where)
    check_keys(votes, VOTE_KEYS, f"{where}.votes")
    counts = {k: require(votes, k, int, f"{where}.votes") for k in sorted(VOTE_KEYS)}
    if any(v < 0 for v in counts.values()):
        raise SpecError(f"{where}.votes: liczby głosów nie mogą być ujemne")
    if sum(counts.values()) > attendees:
        raise SpecError(
            f"{where}.votes: oddano {sum(counts.values())} głosów, "
            f"a obecnych jest {attendees}"
        )
    if counts["for"] <= counts["against"]:
        raise SpecError(
            f"{where}.votes: za ({counts['for']}) nie przewyższa przeciw "
            f"({counts['against']}) - uchwała nie zostałaby podjęta"
        )
    return Candidate(
        handle=handle(require(raw, "handle", str, where), f"{where}.handle", w),
        admitted=admitted,
        resolution=number,
        za=counts["for"],
        przeciw=counts["against"],
        wstrzymujace=counts["abstain"],
    )


def load(spec: dict[str, Any]) -> tuple[Meeting, list[str]]:
    w: list[str] = []
    check_keys(spec, TOP_KEYS, "spec")

    date = require(spec, "date", dt.date, "spec")
    if isinstance(date, dt.datetime):
        raise SpecError("spec.date: sama data, bez godziny (godzina: 'time')")
    time = spec.get("time")
    if time is not None and not isinstance(time, str):
        raise SpecError('spec.time: tekst, np. time = "19:00"')
    voting = spec.get("voting")
    if voting is not None and not isinstance(voting, str):
        raise SpecError("spec.voting: oczekiwano tekstu")

    raw_attendees = require(spec, "attendees", list, "spec")
    attendees = [handle(h, "attendees", w) for h in raw_attendees]
    if not attendees:
        raise SpecError("spec.attendees: lista obecności jest pusta")
    dupes = sorted({h for h in attendees if attendees.count(h) > 1})
    if dupes:
        raise SpecError(f"spec.attendees: powtórzone handle {dupes}")

    chair = person(spec.get("chair"), CHAIR_TITLES, "chair", w)
    secretary = None
    if "secretary" in spec:
        secretary = person(spec["secretary"], SECRETARY_TITLES, "secretary", w)
        if secretary.handle == chair.handle:
            secretary = None
    for p in (chair, secretary):
        if p is not None and p.handle not in attendees:
            raise SpecError(f"@{p.handle} (chair/secretary) nie ma na liście obecności")

    raw_candidates = spec.get("candidate")
    if not isinstance(raw_candidates, list) or not raw_candidates:
        raise SpecError("spec: podaj co najmniej jedną tabelę [[candidate]]")
    candidates = [
        candidate(c, len(attendees), f"candidate[{i}]", w)
        for i, c in enumerate(raw_candidates, start=1)
    ]
    numbers = [c.resolution for c in candidates]
    if len(set(numbers)) != len(numbers):
        raise SpecError(f"candidate: powtórzone numery uchwał {numbers}")
    handles = [c.handle for c in candidates]
    if len(set(handles)) != len(handles):
        raise SpecError(f"candidate: powtórzeni kandydaci {handles}")

    attachments = spec.get("attachments", [])
    if not isinstance(attachments, list) or not all(
        isinstance(a, str) for a in attachments
    ):
        raise SpecError("spec.attachments: lista tekstów")

    meeting = Meeting(
        date=date,
        time=time,
        place=require(spec, "place", str, "spec").strip(),
        voting=voting.strip().rstrip(".") if voting else None,
        attendees=attendees,
        chair=chair,
        secretary=secretary,
        candidates=candidates,
        attachments=attachments,
    )
    return meeting, w


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


def chair_label(m: Meeting) -> str:
    """'przewodniczący i protokolant', 'przewodnicząca', ... (lowercase)."""
    c = "przewodnicząca" if m.chair.feminine else "przewodniczący"
    if m.secretary is None:
        return f"{c} i {'protokolantka' if m.chair.feminine else 'protokolant'}"
    return c


def render_candidate(m: Meeting, n: int, c: Candidate) -> list[str]:
    at = f"@{c.handle}"
    unanimous = c.przeciw == 0 and c.wstrzymujace == 0
    out = [
        f"### {n}. Przyjęcie {at}",
        "",
        f"Członkowie obecni na spotkaniu podjęli uchwałę o przyjęciu {at} "
        "w poczet członków.",
        "Dane wymagane do ewidencji członków zostały przekazane do wiadomości "
        "przedstawiciela Stowarzyszenia ds. urzędowych.",
        "",
        f"## Uchwała nr {c.resolution}",
        "",
        f"**zebrania {ASSOCIATION}\\",
        f"z dnia {polish_date(m.date)}\\",
        f"w sprawie przyjęcia {at}**",
        "",
        "### § 1",
        "",
        f"{at} zostaje {c.admitted} w poczet członków Stowarzyszenia "
        "Hackerspace Szczecin.",
        "",
        "### § 2",
        "",
        "Uchwała wchodzi w życie z dniem podjęcia.",
        "",
    ]
    if m.voting:
        out += [f"Głosowanie przeprowadzono {m.voting}.", ""]
    out += [
        "Uchwała została podjęta jednogłośnie."
        if unanimous
        else "Uchwała została podjęta wymaganą większością głosów.",
        "",
        "Wynik głosowania:",
        "",
        f"- za: {glosy(c.za)};",
        f"- przeciw: {glosy(c.przeciw)};",
        f"- wstrzymujących się: {glosy(c.wstrzymujace)}.",
        "",
    ]
    missing = len(m.attendees) - (c.za + c.przeciw + c.wstrzymujace)
    if missing:
        out += [non_voters_sentence(missing), ""]
    return out


def signature(title: str, p: Person) -> list[str]:
    head = f"{title}:\\\n{p.role}" if p.role else f"{title}:"
    return [head, "", SIGNATURE_LINE, "", p.name, ""]


def render(m: Meeting, images: list[str]) -> str:
    chair = m.chair
    chair_title = "Przewodnicząca" if chair.feminine else "Przewodniczący"
    fem = chair.feminine
    when = f"W dniu {polish_date(m.date)}"
    if m.time:
        when += f" o godz. {m.time}"

    out = [
        f"# Protokół zebrania członków {ASSOCIATION}",
        "",
        f"{when} {m.place} odbyło się zebranie {ASSOCIATION}, "
        'zwanego dalej "Stowarzyszeniem".',
        "",
        "W zebraniu udział wzięli:",
        "",
    ]
    roles = {chair.handle: chair_label(m)}
    names = {chair.handle: chair.name}
    if m.secretary:
        s = m.secretary
        roles[s.handle] = "protokolantka" if s.feminine else "protokolant"
        names[s.handle] = s.name
    # People with a role go last, chair at the very end, as in 2026-10-12.
    ordered = [h for h in m.attendees if h not in roles]
    if m.secretary:
        ordered.append(m.secretary.handle)
    ordered.append(chair.handle)
    for i, h in enumerate(ordered):
        if h in roles:
            end = "." if i == len(ordered) - 1 else ";"
            out.append(f"- @{h}, {names[h]}, jako {roles[h]}{end}")
        else:
            out.append(f"- @{h}")
    out += [
        "",
        f"{chair_title} {'stwierdziła' if fem else 'stwierdził'}, że zebranie "
        "zostało zwołane prawidłowo i jest zdolne do podejmowania uchwał.",
        "",
        "## Porządek zebrania",
        "",
        "1. Otwarcie zebrania.",
    ]
    for n, c in enumerate(m.candidates, start=2):
        out.append(
            f"{n}. Podjęcie uchwały w sprawie przyjęcia @{c.handle} "
            "w poczet członków Stowarzyszenia."
        )
    last = len(m.candidates) + 2
    out += [
        f"{last}. Zamknięcie zebrania.",
        "",
        "Porządek zebrania został przyjęty jednogłośnie.",
        "",
        "## Przebieg zebrania",
        "",
        "### 1. Otwarcie zebrania",
        "",
        f"{chair_title} @{chair.handle} {'otworzyła' if fem else 'otworzył'} "
        f"zebranie i {'przedstawiła' if fem else 'przedstawił'} porządek obrad.",
        "",
    ]
    for n, c in enumerate(m.candidates, start=2):
        out += render_candidate(m, n, c)
    out += [
        f"### {last}. Zamknięcie zebrania",
        "",
        "Wobec wyczerpania porządku obrad "
        + ("przewodnicząca zamknęła" if fem else "przewodniczący zamknął")
        + " zebranie.",
        "",
        "Protokół odczytano i przyjęto bez zastrzeżeń.",
        "",
    ]
    if m.secretary is None:
        out += ["### Podpis", ""]
        secretary = "protokolantka" if fem else "protokolant"
        out += signature(f"{chair_title} zebrania i {secretary}", chair)
    else:
        s = m.secretary
        out += ["### Podpisy", ""]
        out += signature(f"{chair_title} zebrania", chair)
        out += signature("Protokolantka" if s.feminine else "Protokolant", s)

    attachments = [f"Zrzut ekranu z głosowania (`{name}`)." for name in images]
    attachments += [a.strip() for a in m.attachments]
    if attachments:
        out += ["## Załączniki", ""]
        out += [f"{n}. {a}" for n, a in enumerate(attachments, start=1)]
        out.append("")
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# Repository
# --------------------------------------------------------------------------- #


def used_resolutions(year: int, skip: Path | None) -> dict[int, Path]:
    used: dict[int, Path] = {}
    for path in sorted(UCHWALONE.glob(f"{year}-*/README.md")):
        if skip is not None and path.resolve() == skip.resolve():
            continue
        for match in RESOLUTION_RE.finditer(path.read_text(encoding="utf-8")):
            used[int(match.group(1))] = path
    return used


def images_in(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    return sorted(
        p.name
        for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES
    )


def index_entry(m: Meeting, number: int, link: str) -> str:
    yy = m.date.year % 100
    lines = [f"{number}. [Protokół zebrania z dn. {polish_date(m.date)}]({link})"]
    for i, c in enumerate(m.candidates, start=1):
        lines.append(
            f"    {i}. Uchwała nr {c.resolution}/{yy:02d} ws. przyjęcia @{c.handle} "
            "w poczet członków"
        )
    return "\n".join(lines) + "\n"


def update_index(m: Meeting, readme: Path) -> str:
    """Append the protocol to uchwalone/README.md; return what happened."""
    link = readme.resolve().relative_to(UCHWALONE.resolve()).as_posix()
    text = INDEX.read_text(encoding="utf-8")
    if f"]({link})" in text:
        return f"{INDEX.relative_to(REPO_ROOT)}: wpis już istnieje, pomijam"
    top = [int(n) for n in re.findall(r"^(\d+)\. ", text, re.MULTILINE)]
    entry = index_entry(m, max(top, default=0) + 1, link)
    INDEX.write_text(text.rstrip("\n") + "\n" + entry, encoding="utf-8")
    return f"{INDEX.relative_to(REPO_ROOT)}: dopisano protokół"


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Protokół zebrania przyjmującego nowych członków (spec TOML)."
    )
    parser.add_argument("spec", type=Path, help="plik TOML (zob. example.toml)")
    parser.add_argument(
        "-o",
        "--output",
        help="plik wynikowy; domyślnie uchwalone/<date>/README.md, '-' = stdout",
    )
    parser.add_argument(
        "--force", action="store_true", help="nadpisz istniejący protokół"
    )
    parser.add_argument(
        "--index", action="store_true", help="dopisz protokół do uchwalone/README.md"
    )
    args = parser.parse_args(argv)

    try:
        with args.spec.open("rb") as f:
            meeting, warnings = load(tomllib.load(f))
    except (OSError, tomllib.TOMLDecodeError, SpecError) as exc:
        print(f"błąd: {exc}", file=sys.stderr)
        return 2

    to_stdout = args.output == "-"
    out = (
        Path(args.output)
        if args.output and not to_stdout
        else UCHWALONE / meeting.date.isoformat() / "README.md"
    )
    used = used_resolutions(meeting.date.year, skip=out)
    clashes = [
        f"nr {c.resolution} jest już w {used[c.resolution].relative_to(REPO_ROOT)}"
        for c in meeting.candidates
        if c.resolution in used
    ]
    if clashes:
        print(f"błąd: numer uchwały zajęty: {'; '.join(clashes)}", file=sys.stderr)
        return 2
    for warning in warnings:
        print(f"uwaga: {warning}", file=sys.stderr)

    text = render(meeting, images_in(out.parent))
    if to_stdout:
        sys.stdout.write(text)
        if args.index:
            print("uwaga: --index pominięte przy -o -", file=sys.stderr)
        return 0
    if out.exists() and not args.force:
        print(f"błąd: {out} już istnieje (--force, by nadpisać)", file=sys.stderr)
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"zapisano {out}", file=sys.stderr)
    if args.index:
        print(update_index(meeting, out), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
