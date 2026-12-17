"""Tests für bhk_formatter.BHKFormatter (Formatvorlagen V2 und Legacy-Modus)."""
import os
import sys

import pytest
from docx import Document
from docx.oxml.ns import qn

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from bhk_formatter import BHKFormatter, strip_manual_number  # noqa: E402

REFERENZ = os.path.join(ROOT, "templates", "BHK_Referenz.docx")
BRIEFKOPF = os.path.join(ROOT, "templates", "BHK_Briefkopf.docx")
LEGACY = os.path.join(ROOT, "templates", "bhk-base.docx")

pytest.importorskip("mistune")


def convert(md, template=REFERENZ):
    doc = Document(template)
    BHKFormatter(template).convert_to_docx(doc, md)
    return doc


def body(doc):
    """(style_id, numId, ilvl, text) für jeden Absatz mit Text."""
    out = []
    for p in doc.paragraphs:
        if not p.text.strip():
            continue
        ppr = p._p.pPr
        sid = num = ilvl = None
        if ppr is not None:
            ps = ppr.find(qn("w:pStyle"))
            sid = ps.get(qn("w:val")) if ps is not None else None
            numpr = ppr.find(qn("w:numPr"))
            if numpr is not None:
                n = numpr.find(qn("w:numId"))
                i = numpr.find(qn("w:ilvl"))
                num = n.get(qn("w:val")) if n is not None else None
                ilvl = i.get(qn("w:val")) if i is not None else None
        out.append((sid, num, ilvl, p.text))
    return out


@pytest.mark.parametrize("text,expected", [
    ("I. Sachverhalt", "Sachverhalt"),
    ("II. Rechtliche Würdigung", "Rechtliche Würdigung"),
    ("1. Zuständigkeit", "Zuständigkeit"),
    ("1.2 Unterpunkt", "1.2 Unterpunkt"),       # Dezimalgliederung ohne Punkt am Ende bleibt
    ("a. Technische Gründe", "Technische Gründe"),
    ("aa. Lage", "Lage"),
    ("iv. Erschließung", "Erschließung"),
    ("(1) Absatz", "Absatz"),
    ("A. Teil", "Teil"),
    ("Art. 3 GG", "Art. 3 GG"),
    ("Im Übrigen", "Im Übrigen"),
    ("§ 97a GWB", "§ 97a GWB"),
    ("I.", "I."),                              # nur eine Nummer: nicht leeren
])
def test_strip_manual_number(text, expected):
    assert strip_manual_number(text) == expected


def test_headings_use_outline_styles_without_manual_numbers():
    doc = convert("# I. Sachverhalt\n\nText.\n\n## 1. Zuständigkeit\n\n### a. Gründe\n\n"
                  "#### aa. Lage\n\n##### i. Erschließung\n\n###### (1) Tiefer\n")
    rows = body(doc)
    assert [r[0] for r in rows] == ["berschrift1", "ErsterAbsatz", "berschrift2", "berschrift3",
                                    "berschrift4", "berschrift5", "berschrift6"]
    assert rows[0][3] == "Sachverhalt"
    assert rows[2][3] == "Zuständigkeit"
    assert rows[5][3] == "Erschließung"


def test_first_paragraph_then_body_text():
    rows = body(convert("# Titel\n\nErster.\n\nZweiter.\n"))
    assert [r[0] for r in rows] == ["berschrift1", "ErsterAbsatz", "Textkrper"]


def test_bullets_and_nested_bullets():
    rows = body(convert("- eins\n- zwei\n  - unter\n"))
    assert [r[0] for r in rows] == ["Aufzhlungszeichen", "Aufzhlungszeichen", "Aufzhlungszeichen2"]


def test_each_number_block_restarts():
    doc = convert("1) a\n2) b\n\nText dazwischen.\n\n1) c\n2) d\n")
    rows = [r for r in body(doc) if r[0] == "Listennummer"]
    assert len(rows) == 4
    first_block, second_block = {rows[0][1], rows[1][1]}, {rows[2][1], rows[3][1]}
    assert len(first_block) == 1 and len(second_block) == 1 and first_block != second_block
    numbering = doc.part.numbering_part.element
    for num_id in (rows[0][1], rows[2][1]):
        num = [n for n in numbering.findall(qn("w:num")) if n.get(qn("w:numId")) == num_id][0]
        assert num.find(".//" + qn("w:startOverride")).get(qn("w:val")) == "1"


def test_nested_number_shares_parent_instance():
    rows = body(convert("1) a\n2) b\n   1) unter\n"))
    parent = [r for r in rows if r[0] == "Listennummer"][0]
    child = [r for r in rows if r[0] == "Listennummer2"][0]
    assert child[1] == parent[1] and child[2] == "1"


def test_long_dot_list_becomes_randzahl_with_continuation():
    long = "Die Klägerin vertritt weiterhin die unzutreffende Ansicht, es lägen drei getrennte " \
           "Verträge vor; dem wurde hinreichend widersprochen."
    md = f"1. {long}\n\n   Folgeabsatz ohne Zahl.\n\n2. {long}\n"
    rows = body(convert(md))
    assert [r[0] for r in rows] == ["Randzahl", "Listenfortsetzung", "Randzahl"]
    assert rows[0][1] is None          # Randzahl läuft über die Vorlage durch, kein Neustart


def test_short_dot_list_is_listennummer():
    rows = body(convert("1. kurz\n2. auch kurz\n"))
    assert {r[0] for r in rows} == {"Listennummer"}


def test_quote_and_inline_formatting():
    doc = convert("Text mit **fett** und _kursiv_ und ***beides***.\n\n> Zitat\n")
    rows = body(doc)
    assert rows[-1][0] == "Zitat"
    runs = doc.paragraphs[0].runs if doc.paragraphs[0].text else doc.paragraphs[1].runs
    both = [r for r in runs if r.text == "beides"][0]
    assert both.bold and both.italic


def test_template_start_paragraph_removed():
    doc = convert("Nur Text.\n")
    assert doc.paragraphs[0].text == "Nur Text."


def test_placeholder_in_letterhead_template():
    doc = convert("# Sachverhalt\n\nText.\n", BRIEFKOPF)
    texts = [p.text for p in doc.paragraphs]
    assert "{{text}}" not in "".join(texts)
    i = texts.index("Sachverhalt")
    j = texts.index("Mit freundlichen Grüßen")
    assert i < j and texts[i + 1] == "Text."


def test_legacy_template_keeps_old_behaviour():
    doc = convert("## 1. Titel\n\n- Punkt\n", LEGACY)
    paras = [p for p in doc.paragraphs if p.text.strip()]
    assert paras[0].text == "1. Titel" and all(r.bold for r in paras[0].runs)
    assert paras[1].text == "• Punkt"
    assert paras[0].style.name == "BHK_Standard"
