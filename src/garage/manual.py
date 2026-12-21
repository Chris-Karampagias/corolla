"""The owner's manual looked up the way a person does it: in its alphabetical
index first, then on the pages the index points to.

Searching the pages' words alone finds the wrong page as often as the right
one ("λάστιχο" is also the wiper's rubber), and a page close in meaning is not
always the one that answers. The index names each subject and its pages:
"Σκασμένο ελαστικό, Οχήματα χωρίς ρεζέρβα ... 571".
"""

import math
import re
from dataclasses import dataclass

from .models import Document, DocumentPage
from .search import LOOKALIKE, document_url, fold, stem

TITLES = {"el": "αλφαβητικο ευρετηριο", "en": "alphabetical index"}
PAGE_TEXT = 2000  # characters of each page handed to the Βοηθός
TEXT_PAGES = 3  # pages handed with their text
SPEC_PAGES = 2  # and pages of the specifications chapter, where the figures are
SPECS = ("προδιαγραφ", "specification")
ENTRIES = 8

# Words that ask, not say what about.
STOP = {fold(w) for w in """
τι πως πώς που πού ποιο ποια ποιος ποιες ποιοι ποιον κανω κάνω κανουμε κάνουμε κανεις κάνεις αν εάν να
το τα τη την της του των τον ο η οι με σε στο στη στην στα στον στις στους για και ή ειναι είναι μου μας
σου εχει έχει εχω έχω εχουμε έχουμε θελει θέλει θελουν θέλουν πρεπει πρέπει ενα ένα μια μία απο από
οταν όταν δεν μη μην θα λειτουργει λειτουργεί δουλευει δουλεύει γινεται γίνεται αυτοκινητο αυτοκίνητο
αμαξι αμάξι corolla toyota ποσα πόσα ποσο πόσο ποση πόση ποσες πόσες ποσοι πόσοι παιρνει παίρνει
χρειαζεται χρειάζεται σημαινει σημαίνει βαζω βάζω βαλω βάλω μπορω μπορώ ενας ένας
what how do does did i we the a an to if is are of my our in on for with when should can it its car
much many mean means need needs take takes
""".split()}

# Everyday words for the manual's own (on the left, the start of a folded word).
SAME = {
    "λαστιχ": ("ελαστικ",), "ροδα": ("τροχ", "ελαστικ"), "ροδεσ": ("τροχ", "ελαστικ"), "ζαντ": ("τροχ",),
    "πορτμπαγκαζ": ("αποσκευ",), "μπαγκαζ": ("αποσκευ",), "βενζιν": ("καυσιμ",), "ρεζερβουαρ": ("καυσιμ",),
    "πορτακ": ("θυρα",), "κλιματιστικ": ("κλιματισμ",), "aircondition": ("κλιματισμ",), "μηχαν": ("κινητηρ",),
    "καθρεφτ": ("καθρεπτ",), "φαναρ": ("φωτ",), "τρυπ": ("σκασ",), "καθαριστηρ": ("υαλοκαθαριστηρ",),
    "λιτρ": ("χωρητικοτ",), "litre": ("capacity",), "liter": ("capacity",),
}

PAGES_AT_END = re.compile(r"(\d{1,3}(?:\s*,\s*\d{1,3})*)\s*,?\s*$")
VARIANT = re.compile(r"^(οχηματα|vehicles)\b")  # the index's "Οχήματα με …", "Vehicles without …"
SEE = re.compile(r"→\s*(?:Σελ|P)\.?\s*(\d{1,3}(?:\s*,\s*\d{1,3})*)")


@dataclass
class Entry:
    heading: str  # the subject it is listed under, if any
    label: str
    pages: list[int]

    @property
    def text(self) -> str:
        return f"{self.heading}: {self.label}" if self.heading else self.label


def manual(language: str = "el") -> Document | None:
    """The manual in that language: the one whose last pages are its index."""
    title = TITLES.get(language, TITLES["el"])
    found = {}
    for document_id, number in DocumentPage.objects.filter(
        document__kind="manual", folded__contains=title
    ).values_list("document_id", "number"):
        found.setdefault(document_id, []).append(number)
    if not found:
        return None
    return Document.objects.filter(pk=max(found, key=lambda pk: len(found[pk]))).first()


def _index_pages(document, language):
    title = TITLES.get(language, TITLES["el"])
    half = document.pages.count() // 2
    return [p for p in document.pages.filter(number__gt=half).order_by("number")
            if title in p.folded[:80]]


def _initial(text: str) -> str:
    for char in fold(text):
        if char.isalnum():
            return char.translate(LOOKALIKE)
    return ""


def _split(line: str) -> tuple[str, list[int]]:
    """The words of an index line and the pages at its end."""
    match = PAGES_AT_END.search(line)
    if not match:
        return line, []
    head = line[: match.start()]
    if re.search(r"\d[.,]$", head):  # a figure such as 2.0, not a page
        return line, []
    return head.rstrip(" .…·"), [int(n) for n in re.findall(r"\d+", match.group(1))]


def _join(lines: list[str]) -> str:
    text = lines[0]
    for line in lines[1:]:
        if text.endswith("-") and line[:1].islower():
            text = text[:-1] + line
        else:
            text = f"{text} {line}"
    return text


def _continues(lines: list[str], line: str) -> bool:
    text = _join(lines)
    return (line[:1].islower() or line[:1] in ")-–" or text.endswith(("-", ","))
            or text.count("(") > text.count(")"))


def entries(document, language: str = "el") -> list[Entry]:
    """The index read into its entries. A subject without pages of its own
    heads the lines under it; a line starting with the section's letter is a
    subject of its own again."""
    title = TITLES.get(language, TITLES["el"])
    out, heading, sub, letter = [], "", "", ""
    unit, pages = [], []

    def top(text):
        return not letter or _initial(text) == letter

    def flush():
        nonlocal heading, sub, letter
        if not unit:
            return
        text = _join(unit)
        if pages:
            under = "" if top(text) else ": ".join(filter(None, [heading, sub]))
            out.append(Entry(under, text, list(pages)))
        elif top(text):
            heading, sub = text, ""
            letter = letter or _initial(text)
        else:
            sub = text
        unit.clear()
        pages.clear()

    for page in _index_pages(document, language):
        for raw in page.text.splitlines():
            line = " ".join(raw.split())
            if not line or title in fold(line):
                continue
            head, numbers = _split(line)
            if not head.strip(" .…"):
                if unit and numbers:  # the pages of the line above
                    pages.extend(numbers)
                continue
            if len(head) == 1 and head.isalpha():  # a new letter
                flush()
                letter, heading, sub = _initial(head), "", ""
                continue
            if unit and not pages and _continues(unit, head):
                unit.append(head)
                pages.extend(numbers)
                continue
            flush()
            unit.append(head)
            pages.extend(numbers)
    flush()
    return out


def _words(query: str) -> list[list[str]]:
    """Each word of the question that says what about, with the manual's word
    for it when it has another."""
    out = []
    for word in re.findall(r"\w+", fold(query)):
        if word in STOP or len(word) < 2:
            continue
        forms = [stem(word)]
        for start, others in SAME.items():
            if word.startswith(start):
                forms += others
        out.append(forms)
    return out


def _matches(form: str, token: str) -> bool:
    if len(form) <= 3:
        return token == form
    same = 0
    for a, b in zip(form, token):
        if a != b:
            break
        same += 1
    # "σκασε" finds "σκασμένο", "πορτοκαλ" not "πόρτες".
    return same >= 4 and same >= len(form) - 2


def _found(forms, tokens) -> bool:
    return any(_matches(f, t) for f in forms for t in tokens)


def lookup(document, query: str, language: str = "el", loose: bool = False) -> list[tuple[Entry, int]]:
    """The index entries for a question, best first, each with how many of
    its words they have: at least half of them, or one when loose."""
    words = _words(query)
    if not words:
        return []
    scored = []
    for entry in entries(document, language):
        label = re.findall(r"\w+", fold(entry.label))
        heading = re.findall(r"\w+", fold(entry.heading))
        hits = score = 0
        for forms in words:
            if _found(forms, label):
                hits, score = hits + 1, score + 2
            elif _found(forms, heading):
                hits, score = hits + 1, score + 1
        if hits >= (1 if loose else max(1, math.ceil(len(words) / 2))):
            scored.append((entry, hits, score))
    scored.sort(key=lambda s: (-s[1], -s[2], len(s[0].text)))
    return [(entry, hits) for entry, hits, _ in scored]


def _page_text(page) -> str:
    """The page's text with its lines, which keep the rows of its tables,
    and words broken across lines whole again."""
    lines = [" ".join(line.split()) for line in page.text.splitlines()]
    text = "\n".join(line for line in lines if line)
    text = re.sub(r"(\w)-\n(?=[a-zα-ωάέήίόύώϊϋΐΰ])", r"\1", text)
    return text[:PAGE_TEXT] + ("…" if len(text) > PAGE_TEXT else "")


def _by_words(document, query: str) -> list[int]:
    """Pages with most of the question's words, when the index has none."""
    words = _words(query)
    if not words:
        return []
    counted = []
    for page in document.pages.only("number", "folded"):
        tokens = re.findall(r"\w+", page.folded)
        hits = sum(_found(forms, tokens) for forms in words)
        if hits == len(words):
            counted.append((page.number, sum(page.folded.count(f[0]) for f in words)))
    counted.sort(key=lambda c: -c[1])
    return [number for number, _ in counted[:TEXT_PAGES]]


def _specifications(document, query: str) -> list[int]:
    """Pages of the specifications chapter with every word of the question:
    the tables of pressures, capacities and sizes."""
    words = _words(query)
    if not words:
        return []
    counted = []
    for page in document.pages.only("number", "folded"):
        if not any(s in page.folded[:80] for s in SPECS):
            continue
        tokens = re.findall(r"\w+", page.folded)
        if all(_found(forms, tokens) for forms in words):
            counted.append(page.number)
    return counted[:SPEC_PAGES]


def _by_meaning(document, query: str) -> list[int]:
    from . import semantic

    if not semantic.enabled():
        return []
    try:
        rows = semantic.nearest(query.lower(), 20)
    except Exception:
        return []
    start = f"docpage:{document.pk}:"
    return [int(r.key.rsplit(":", 1)[1]) for r in rows if r.key.startswith(start)][:TEXT_PAGES]


def answer_pages(query: str, language: str = "el") -> dict:
    """What the Βοηθός reads for a question about the car."""
    document = manual(language)
    if not document:
        return {"error": "Δεν υπάρχει εγχειρίδιο με ευρετήριο σε αυτή τη γλώσσα."}
    found = lookup(document, query, language)
    best = found[0][1] if found else 0
    numbers = []
    for entry, hits in found:
        if hits < best:
            break
        numbers += [n for n in entry.pages if n not in numbers]
    how = "index"
    if not numbers:
        numbers, how = _by_words(document, query), "words"
    if not numbers:
        numbers, how = _by_meaning(document, query), "meaning"
    if not numbers:
        found = lookup(document, query, language, loose=True)
        for entry, _ in found[:2]:
            numbers += [n for n in entry.pages if n not in numbers]
        how = "index, some words"
    # A subject often goes on to the next page.
    for number in list(numbers):
        if len(numbers) >= TEXT_PAGES:
            break
        if number + 1 not in numbers:
            numbers.insert(numbers.index(number) + 1, number + 1)
    specs = [n for n in _specifications(document, query) if n not in numbers[:TEXT_PAGES]]
    wanted = numbers[:TEXT_PAGES] + specs
    pages = {p.number: p for p in document.pages.filter(number__in=wanted)}
    read, figures, see = [], [], []
    for number in wanted:
        page = pages.get(number)
        if not page:
            continue
        text = _page_text(page)
        (figures if number in specs else read).append(
            {"page": number, "link": document_url(document, number), "text": text})
        for match in SEE.finditer(text):
            see += [int(n) for n in re.findall(r"\d+", match.group(1))]
    shown = {r["page"] for r in read + figures}
    # "Σκασμένο ελαστικό: Οχήματα με ρεζέρβα / Οχήματα χωρίς ρεζέρβα"
    variants = [e.text for e, hits in found if hits == best and VARIANT.match(fold(e.label))]
    return {
        "manual": {"id": document.pk, "title": document.name},
        "found_by": how,
        "variants": variants if len(variants) > 1 else [],
        "index": [{"entry": e.text, "pages": e.pages} for e, _ in found[:ENTRIES]],
        "pages": read,
        "specifications": figures,
        "more_pages": [n for n in numbers[TEXT_PAGES:] if n not in shown][:6],
        "see_also": sorted(set(see) - shown)[:8],
    }
