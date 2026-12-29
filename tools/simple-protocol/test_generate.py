"""Tests for the admission protocol generator.

Run: python3 -m unittest discover -s tools/simple-protocol
"""

from __future__ import annotations

import copy
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import generate  # noqa: E402
from generate import SpecError, glosy, load, non_voters_sentence, render  # noqa: E402

# Synthetic people only: no real member's handle or name belongs in the tests.
FIXTURE_TOML = """
date = 2026-10-12
time = "18:00"
place = "przy ulicy Przykładowej 1 w Szczecinie"
attendees = [
  "czlonek01", "czlonek02", "czlonek03", "czlonek04", "czlonek05",
  "czlonek06", "czlonek07", "czlonek08", "sekretarz01", "przewodniczacy01",
]
attachments = [
  "Podpisy obecnych na zebraniu w dniu 12 października 2026 r.",
]

[chair]
handle = "przewodniczacy01"
name = "Jan Kowalski"
title = "Przewodniczący"
role = "przedstawiciel Stowarzyszenia do spraw urzędowych"

[[candidate]]
handle = "kandydat01"
admitted = "przyjęty"
resolution = 6
votes = { for = 10, against = 0, abstain = 0 }

[[candidate]]
handle = "kandydat02"
admitted = "przyjęty"
resolution = 7
votes = { for = 10, against = 0, abstain = 0 }
"""
EXAMPLE = tomllib.loads(FIXTURE_TOML)


def spec(**changes):
    result = copy.deepcopy(EXAMPLE)
    result.update(changes)
    return result


def rendered(s, images=()):
    meeting, _ = load(s)
    return render(meeting, list(images))


class PolishTest(unittest.TestCase):
    def test_glosy(self):
        cases = {
            0: "0 głosów",
            1: "1 głos",
            2: "2 głosy",
            4: "4 głosy",
            5: "5 głosów",
            12: "12 głosów",
            22: "22 głosy",
            112: "112 głosów",
        }
        for n, text in cases.items():
            self.assertEqual(glosy(n), text)

    def test_non_voters(self):
        self.assertEqual(
            non_voters_sentence(1),
            "1 osoba spośród obecnych nie wzięła udziału w głosowaniu.",
        )
        self.assertIn("2 osoby spośród obecnych nie wzięły", non_voters_sentence(2))
        self.assertIn("5 osób spośród obecnych nie wzięło", non_voters_sentence(5))


class RenderTest(unittest.TestCase):
    def test_names_and_numbers(self):
        text = rendered(spec())
        self.assertIn(
            "- @przewodniczacy01, Jan Kowalski, jako przewodniczący i protokolant.",
            text,
        )
        self.assertIn("## Uchwała nr 6", text)
        self.assertIn("@kandydat01 zostaje przyjęty w poczet członków", text)
        self.assertIn("w sprawie przyjęcia @kandydat02**", text)

    def test_wording_matches_2026_10_12(self):
        # The fixed wording (no names) must match the protocol it was modelled on.
        text = rendered(spec())
        original = (generate.UCHWALONE / "2026-10-12" / "README.md").read_text(
            encoding="utf-8"
        )
        for line in [
            "zostaje przyjęty w poczet członków Stowarzyszenia Hackerspace Szczecin.",
            "Dane wymagane do ewidencji członków zostały przekazane do wiadomości "
            "przedstawiciela Stowarzyszenia ds. urzędowych.",
            "Uchwała wchodzi w życie z dniem podjęcia.",
            "Uchwała została podjęta jednogłośnie.",
            "- wstrzymujących się: 0 głosów.",
            "Porządek zebrania został przyjęty jednogłośnie.",
            "Wobec wyczerpania porządku obrad przewodniczący zamknął zebranie.",
            "Protokół odczytano i przyjęto bez zastrzeżeń.",
        ]:
            self.assertIn(line, text)
            self.assertIn(line, original)

    def test_unanimous_vs_majority(self):
        self.assertIn("podjęta jednogłośnie", rendered(spec()))
        s = spec()
        s["candidate"][0]["votes"] = {"for": 8, "against": 1, "abstain": 1}
        self.assertIn("podjęta wymaganą większością głosów", rendered(s))

    def test_non_voters_after_results(self):
        s = spec()
        s["candidate"][0]["votes"] = {"for": 7, "against": 0, "abstain": 1}
        text = rendered(s)
        results = text.index("- wstrzymujących się: 1 głos.")
        sentence = text.index("2 osoby spośród obecnych nie wzięły udziału")
        self.assertLess(results, sentence)
        self.assertLess(sentence, text.index("### 3. Przyjęcie @kandydat02"))

    def test_feminine_chair_and_candidate(self):
        s = spec()
        s["chair"]["title"] = "Przewodnicząca"
        s["candidate"][0]["admitted"] = "przyjęta"
        text = rendered(s)
        self.assertIn("jako przewodnicząca i protokolantka.", text)
        self.assertIn("Przewodnicząca stwierdziła", text)
        self.assertIn("otworzyła zebranie i przedstawiła", text)
        self.assertIn("przewodnicząca zamknęła zebranie", text)
        self.assertIn("Przewodnicząca zebrania i protokolantka:", text)
        self.assertIn("@kandydat01 zostaje przyjęta", text)

    def test_separate_secretary(self):
        s = spec(
            secretary={
                "handle": "sekretarz01",
                "name": "Anna Nowak",
                "title": "Protokolant",
            }
        )
        text = rendered(s)
        self.assertIn(
            "- @sekretarz01, Anna Nowak, jako protokolant;\n"
            "- @przewodniczacy01, Jan Kowalski, jako przewodniczący.\n",
            text,
        )
        self.assertIn("### Podpisy", text)
        self.assertIn("Protokolant:\n", text)

    def test_voting_and_images(self):
        s = spec(voting="za pomocą ankiety w komunikatorze Discord.")
        text = rendered(s, images=["poll.png"])
        self.assertIn(
            "Głosowanie przeprowadzono za pomocą ankiety w komunikatorze Discord.",
            text,
        )
        self.assertIn("1. Zrzut ekranu z głosowania (`poll.png`).", text)
        self.assertIn(
            "2. Podpisy obecnych na zebraniu w dniu 12 października 2026 r.\n", text
        )


class ValidationTest(unittest.TestCase):
    def assertSpecError(self, s, pattern):
        with self.assertRaisesRegex(SpecError, pattern):
            load(s)

    def test_more_votes_than_attendees(self):
        s = spec()
        s["candidate"][0]["votes"] = {"for": 11, "against": 0, "abstain": 0}
        self.assertSpecError(s, "obecnych jest 10")

    def test_rejection_is_error(self):
        s = spec()
        s["candidate"][0]["votes"] = {"for": 3, "against": 3, "abstain": 4}
        self.assertSpecError(s, "nie przewyższa")

    def test_chair_must_attend(self):
        s = spec()
        s["chair"]["handle"] = "ghost"
        self.assertSpecError(s, "nie ma na liście obecności")

    def test_duplicate_attendee(self):
        self.assertSpecError(spec(attendees=["a1", "a1"]), "powtórzone")

    def test_duplicate_resolution_number(self):
        s = spec()
        s["candidate"][1]["resolution"] = 6
        self.assertSpecError(s, "numery uchwał")

    def test_unknown_key(self):
        s = spec()
        s["candidate"][0]["vote"] = s["candidate"][0].pop("votes")
        self.assertSpecError(s, "nieznane klucze")

    def test_top_key_inside_table_hint(self):
        s = spec()
        s["candidate"][1]["attachments"] = s.pop("attachments")
        self.assertSpecError(s, "przenieś je nad pierwszą tabelę")

    def test_bad_gender_word(self):
        s = spec()
        s["candidate"][0]["admitted"] = "przyjęte"
        self.assertSpecError(s, "admitted")

    def test_display_name_warns(self):
        s = spec(attendees=EXAMPLE["attendees"] + ["Jan K"])
        _, warnings = load(s)
        self.assertTrue(any("nazwa wyświetlana" in w for w in warnings))


class TemplateTest(unittest.TestCase):
    """example.toml is a template: valid TOML, member handles, blanks to fill."""

    def setUp(self):
        with (HERE / "example.toml").open("rb") as f:
            self.template = tomllib.load(f)

    def test_member_list_is_clean(self):
        attendees = self.template["attendees"]
        self.assertEqual(len(attendees), len(set(attendees)))
        for h in attendees:
            self.assertRegex(h, generate.HANDLE_RE)

    def test_blanks_must_be_filled(self):
        with self.assertRaisesRegex(SpecError, "pusty handle"):
            load(self.template)

    def test_filled_template_renders(self):
        s = copy.deepcopy(self.template)
        member = s["attendees"][0]
        s["chair"].update(handle=member, name="Imię Nazwisko")
        s["candidate"][0].update(handle="kandydat", resolution=99)
        self.assertIn("## Uchwała nr 99", rendered(s))
        s["candidate"][0]["resolution"] = 0
        with self.assertRaisesRegex(SpecError, "dodatni"):
            load(s)


class RepositoryTest(unittest.TestCase):
    def test_used_resolutions(self):
        used = generate.used_resolutions(2026, skip=None)
        self.assertIn(5, used)
        self.assertIn(10, used)
        skip = generate.UCHWALONE / "2026-10-12" / "README.md"
        self.assertNotIn(6, generate.used_resolutions(2026, skip=skip))

    def test_cli_refuses_used_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            spec_file = Path(tmp) / "protokol.toml"
            spec_file.write_text(FIXTURE_TOML, encoding="utf-8")
            out = Path(tmp) / "README.md"
            code = generate.main([str(spec_file), "-o", str(out)])
            self.assertEqual(code, 2)
            self.assertFalse(out.exists())

    def test_update_index(self):
        meeting, _ = load(spec(date=generate.dt.date(2026, 11, 3)))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            uchwalone = root / "uchwalone"
            (uchwalone / "2026-11-03").mkdir(parents=True)
            index = uchwalone / "README.md"
            index.write_text("# Teksty\n\n1. [A](a/README.md)\n    1. x\n")
            saved = (generate.REPO_ROOT, generate.UCHWALONE, generate.INDEX)
            generate.REPO_ROOT, generate.UCHWALONE, generate.INDEX = (
                root,
                uchwalone,
                index,
            )
            try:
                readme = uchwalone / "2026-11-03" / "README.md"
                generate.update_index(meeting, readme)
                again = generate.update_index(meeting, readme)
            finally:
                generate.REPO_ROOT, generate.UCHWALONE, generate.INDEX = saved
            text = index.read_text()
        self.assertIn(
            "2. [Protokół zebrania z dn. 3 listopada 2026 r.](2026-11-03/README.md)",
            text,
        )
        self.assertIn(
            "    2. Uchwała nr 7/26 ws. przyjęcia @kandydat02 w poczet członków",
            text,
        )
        self.assertIn("już istnieje", again)
        self.assertEqual(text.count("2026-11-03/README.md"), 1)


if __name__ == "__main__":
    unittest.main()
