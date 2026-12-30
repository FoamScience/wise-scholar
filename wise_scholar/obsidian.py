"""A course as a folder of Markdown notes for Obsidian: one note per course, module, unit, lesson, card, mistake,
project and word, linked with wikilinks and carrying properties, so the learner's record becomes a graph."""

import base64
import io
import json
import logging
import re
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import course_files, db, figures, model_snapshot, quiz, widgets, wiseboard

log = logging.getLogger("wise_scholar.obsidian")

BOARD_LINES = 200
# What one export spends on drawing boards, and how much of a hand-out inline board drawings may take; past either,
# boards are their text.
EXPORT_BOARDS = 40
EXPORT_SECONDS = 120
INLINE_BOARDS = 8 * 1024 * 1024
# Folder and property names are fixed in English so a re-export lands on the same files; the text inside a note
# follows the learner's language.
FOLDER = "Wise Scholar"
WORDS = {
    "en": {
        "course": "Course", "modules": "Modules", "units": "Units", "lessons": "Lessons", "cards": "Cards", "mistakes": "Mistakes",
        "projects": "Projects", "words": "Vocabulary", "interview": "Interview", "placement": "Placement", "scope": "Scope",
        "hours": "Planned teaching time: {} hours", "level": "Level", "holds": "Has", "lacks": "Ends at", "mastery": "Mastery", "placed_out": "placed out",
        "builds_on": "Earlier unit", "attempts": "Attempts", "hints": "Hints", "solution": "Solution", "your_answer": "Your answer",
        "sure": "{}% sure", "right": "right", "wrong": "wrong", "answer": "Answer", "explanation": "Explanation",
        "feedback": "Feedback", "files": "Files", "run": "Run command", "output": "Last run", "tutor": "Tutor", "you": "You",
        "milestones": "Milestones", "done": "done", "open": "open", "note": "Your note", "said": "You said",
        "correct": "Right answer", "resolved": "resolved", "pinned": "pinned", "unit_covered": "Unit covered", "roleplay_finished": "Role-play finished", "result": "Result",
        "glossary": "Glossary", "known": "known", "learning": "learning", "seen_in": "Seen in", "flashcards": "Review cards",
        "pretest": "Opening question", "gave_up": "gave up", "solved": "solved", "unanswered": "not answered", "cast": "Cast",
        "claims": "Claims", "follows_from": "Follows from", "leads_to": "Leads to", "grounded_by": "Grounded by", "grounds": "Grounds", "contrasts": "Looks like but differs from", "taught_in": "Taught in", "checked_by": "Checked by", "held": "held", "fading": "fading", "shaky": "shaky", "unseen": "not checked yet",
        "map": "Course map", "quick_check": "Quick check", "exercise": "Exercise", "challenge": "Task", "solution_n": "Solution {}", "unknown": "I don't know", "helper": "What you need to know", "limits": "Where this stops matching the real thing: {}", "starts_at": "starts at {}", "belief": "Behind this answer", "board": "Board",
    },
    "fr": {
        "course": "Cours", "modules": "Modules", "units": "Unités", "lessons": "Leçons", "cards": "Cartes", "mistakes": "Erreurs",
        "projects": "Projets", "words": "Vocabulaire", "interview": "Entretien", "placement": "Test de niveau", "scope": "Cadre",
        "hours": "Temps d'enseignement prévu : {} heures", "level": "Niveau", "holds": "Acquis", "lacks": "S'arrête à", "mastery": "Maîtrise", "placed_out": "déjà acquis",
        "builds_on": "Unité précédente", "attempts": "Tentatives", "hints": "Indices", "solution": "Solution", "your_answer": "Votre réponse",
        "sure": "sûr à {} %", "right": "juste", "wrong": "faux", "answer": "Réponse", "explanation": "Explication",
        "feedback": "Retour", "files": "Fichiers", "run": "Commande d'exécution", "output": "Dernière exécution", "tutor": "Tuteur", "you": "Vous",
        "milestones": "Jalons", "done": "fait", "open": "ouvert", "note": "Votre note", "said": "Vous avez dit",
        "correct": "Bonne réponse", "resolved": "résolue", "pinned": "épinglée", "unit_covered": "Unité couverte", "roleplay_finished": "Jeu de rôle terminé", "result": "Résultat",
        "glossary": "Glossaire", "known": "connu", "learning": "en cours", "seen_in": "Vu dans", "flashcards": "Cartes de révision",
        "pretest": "Question d'ouverture", "gave_up": "abandon", "solved": "résolu", "unanswered": "sans réponse", "cast": "Émission",
        "claims": "Notions", "follows_from": "Découle de", "leads_to": "Mène à", "grounded_by": "Appuyée par", "grounds": "Appuie", "contrasts": "Ressemble à mais diffère de", "taught_in": "Vue dans", "checked_by": "Vérifiée par", "held": "acquise", "fading": "à revoir", "shaky": "fragile", "unseen": "pas encore vérifiée",
        "map": "Plan du cours", "quick_check": "Question rapide", "exercise": "Exercice", "challenge": "Tâche", "solution_n": "Solution {}", "unknown": "Je ne sais pas", "helper": "Ce qu'il faut savoir", "limits": "Là où cela cesse de correspondre au réel : {}", "starts_at": "au départ {}", "belief": "Derrière cette réponse", "board": "Tableau",
    },
    "ar": {
        "course": "الدورة", "modules": "الوحدات الكبرى", "units": "الوحدات", "lessons": "الدروس", "cards": "البطاقات", "mistakes": "الأخطاء",
        "projects": "المشاريع", "words": "المفردات", "interview": "المقابلة", "placement": "اختبار تحديد المستوى", "scope": "النطاق",
        "hours": "وقت التدريس المخطط: {} ساعة", "level": "المستوى", "holds": "المكتسب", "lacks": "يتوقف عند", "mastery": "الإتقان", "placed_out": "مُتقَن مسبقًا",
        "builds_on": "الوحدة السابقة", "attempts": "المحاولات", "hints": "التلميحات", "solution": "الحل", "your_answer": "جوابك",
        "sure": "واثق بنسبة {}٪", "right": "صحيح", "wrong": "خطأ", "answer": "الجواب", "explanation": "الشرح",
        "feedback": "الملاحظات", "files": "الملفات", "run": "أمر التشغيل", "output": "آخر تشغيل", "tutor": "المعلّم", "you": "أنت",
        "milestones": "المراحل", "done": "منجز", "open": "مفتوح", "note": "ملاحظتك", "said": "قلت",
        "correct": "الجواب الصحيح", "resolved": "تم حلّه", "pinned": "مثبّت", "unit_covered": "اكتملت الوحدة", "roleplay_finished": "انتهى لعب الأدوار", "result": "النتيجة",
        "glossary": "المسرد", "known": "معروف", "learning": "قيد التعلم", "seen_in": "ورد في", "flashcards": "بطاقات المراجعة",
        "pretest": "سؤال البداية", "gave_up": "استسلام", "solved": "محلول", "unanswered": "بلا إجابة", "cast": "حلقة",
        "claims": "المعارف", "follows_from": "تُستنتج من", "leads_to": "تؤدي إلى", "grounded_by": "تدعمها", "grounds": "تدعم", "contrasts": "تشبه لكنها تختلف عن", "taught_in": "دُرِّست في", "checked_by": "تحقق منها", "held": "مكتسبة", "fading": "تحتاج مراجعة", "shaky": "هشّة", "unseen": "لم تُختبر بعد",
        "map": "خريطة الدورة", "quick_check": "سؤال سريع", "exercise": "تمرين", "challenge": "مهمة", "solution_n": "الحل {}", "unknown": "لا أعرف", "helper": "ما تحتاج إلى معرفته", "limits": "حيث يتوقف عن مطابقة الواقع: {}", "starts_at": "يبدأ عند {}", "belief": "وراء هذه الإجابة", "board": "سبورة",
    },
}
CARD_KINDS = ("challenge", "exercise", "quiz", "speaking")
TITLE_CHARS = 80
# Canvas layout, in Obsidian canvas units.
NODE = (260, 70)
GAP = (40, 20)


def _name(text: str, limit: int = TITLE_CHARS) -> str:
    """A file name Obsidian and every filesystem accept: no link or path characters, one line, bounded."""
    text = re.sub(r"[\[\]#^|\\/:*?\"<>\r\n]+", " ", text.replace("`", ""))
    text = " ".join(text.split()).strip(" .")
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] if " " in text[:limit] else text[:limit]
    return text.rstrip(" .") or "untitled"


def _yaml(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_yaml(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False)


def _front(props: dict) -> str:
    return "---\n" + "".join(f"{k}: {_yaml(v)}\n" for k, v in props.items() if v is not None) + "---\n"


def _callout(kind: str, title: str, body: str, folded: bool = True, plain: bool = False) -> str:
    """An Obsidian callout; plain: a bold title and a quote, for pages that are not Obsidian."""
    lines = body.strip().splitlines() or [""]
    head = f"**{title}**\n>" if plain else f"> [!{kind}]{'-' if folded else ''} {title}"
    return f"{head}\n" + "\n".join(f"> {line}" for line in lines) + "\n"


def _credits(credits: list[dict]) -> str:
    """The attribution line under a figure composed from art packs; empty for a figure the tutor drew alone."""
    if not credits:
        return ""
    packs = ", ".join(f"[{_plain(p)}]({u})" for p, u in dict((c["pack"], c["url"]) for c in credits).items())
    return "*Art: " + ", ".join(f"{_plain(c['name'])} ({_plain(c['author'])}, {c['licence']})" for c in credits) + f" · {packs}*\n"


WEB_SOURCE = re.compile(r"https?://[^\s()<>]+")


def _redrawn(sources: list[dict]) -> str:
    """The attribution line under a board that draws redrawn images: each image's title, author and licence, linked
    to its page when its source is an address."""
    if not sources:
        return ""
    named = [
        (f"[{_plain(s['title'])}]({s['source']})" if WEB_SOURCE.fullmatch(s["source"]) else f"{_plain(s['title'])}, {_plain(s['source'])}")
        + f" ({_plain(s['author'])}, {_plain(s['licence'])})"
        for s in sources
    ]
    return "*Redrawn from " + "; ".join(named) + "*\n"


PART_LINK = re.compile(r"\[([^\]\n]+)\]\(#part-[-\w]+\)")


def _unlink_parts(text: str) -> str:
    """A term linked to a figure part (`[term](#part-id)`) as the bare term: on paper and in a vault it links nowhere."""
    return PART_LINK.sub(r"\1", text)


def _plain(text: str) -> str:
    """Text that stays text inside Markdown emphasis and links."""
    return re.sub(r"([*_\[\]()`\\])", r"\\\1", text)


def _board_said(d: dict) -> list[dict]:
    doc = d.get("doc")
    elements = doc["elements"] if isinstance(doc, dict) and isinstance(doc.get("elements"), list) else []
    return [e for e in elements if isinstance(e, dict) and isinstance(e.get("alt"), str) and e["alt"].strip()]


def _inert(text: str) -> str:
    """Text from a board's ink that stays text: no Markdown, and no HTML where the Markdown is shown as a page."""
    return _plain(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# Marks that Obsidian reads as math, comments, strikethrough or highlights, also inside a link's address.
OBSIDIAN_MARK = re.compile(r"\$|%%|~~|==|`")


def _bare(text: str) -> str:
    """Text with every mark that Markdown or Obsidian could read escaped, the colon too, so no address becomes a link."""
    return re.sub(r"([!#$%*+/:=?@\[\\\]^_`{|}~()-])", r"\\\1", text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _model_credit(credit: str) -> str:
    """The attribution line under a model: plain text with its web addresses as links, since an imported course may have
    written it. `<address>` is a link even after a `!`, which would make `[...](address)` an image."""
    if not credit:
        return ""
    pieces, at = [], 0
    for address in WEB_SOURCE.finditer(credit):
        if not OBSIDIAN_MARK.search(address[0]):
            pieces += [_bare(credit[at:address.start()]), f"<{address[0]}>"]
            at = address.end()
    return f"*{''.join(pieces)}{_bare(credit[at:])}*\n"


def _alt(text: str) -> str:
    return " ".join(text.replace("]", ")").replace("[", "(").split())


def _list(head: str, entries: list[str]) -> list[str]:
    """A titled list after a blank line; nothing when it is empty."""
    return ["", head, *entries] if entries else []


def _first_line(text: str, fallback: str) -> str:
    return text.splitlines()[0] if text.strip() else fallback


def _code(text: str, lang: str = "") -> str:
    fence = "`" * max(3, max((len(m) for m in re.findall(r"`{3,}", text)), default=0) + 1)
    return f"{fence}{lang}\n{text.rstrip()}\n{fence}\n"


class Vault:
    """Builds the notes of one course; paths are vault-relative so links stay valid beside other courses."""

    def __init__(self, course_id: int, inline: bool = False, solutions: bool = True, boards: dict[int, list[str]] | None = None):
        """inline: cards and figures written into the lesson text (a hand-out) instead of linked notes;
        solutions: False leaves out solutions, hints, keys and attempts (a student's copy);
        boards: each board's pages as clean SVG by block id, drawn by the caller; a board without them is its text."""
        self.inline, self.solutions, self.boards = inline, solutions, boards or {}
        self.inline_left = INLINE_BOARDS
        self.course = db.course(course_id)
        self.authored = self.course["mode"] == "teacher"
        self.profile = db.profile(self.course["profile_id"])
        self.t = WORDS.get(self.profile["locale"], WORDS["en"])
        self.root = f"{FOLDER}/{_name(self.course['topic'])}"
        mine = _name(self.course["topic"]).lower()
        if any(_name(t["topic"]).lower() == mine for t in db.rows("SELECT topic FROM courses WHERE id < ?", course_id)):
            self.root += f" ({course_id})"
        self.files: dict[str, bytes] = {}
        self.names: dict[tuple, str] = {}
        self.concepts = db.concept_view(course_id)
        self.lessons = self._load_lessons(course_id)
        self.capstones = db.capstones(course_id)
        self.errors = db.errors(self.course["profile_id"], course_id)
        self.workspace = db.WORKSPACE / self.course["slug"]
        self.cards = {e["card_id"]: db.card(e["card_id"]) for e in self.errors if e.get("card_id")}
        self._load_claims(course_id, inline)
        self.by_card = {
            block["data"]["card_id"]: block
            for lesson in self.lessons
            for block in lesson["blocks"]
            if block["kind"] in CARD_KINDS and block["data"].get("card_id")
        }
        self.answered = {
            b["data"]["card_id"] for lesson in self.lessons for b in lesson["blocks"]
            if b["kind"] == "quiz" and b["data"].get("card_id") and b["data"].get("answer") is not None
        }
        self._assign_names()

    @staticmethod
    def _load_lessons(course_id: int) -> list[dict]:
        lessons = db.rows("SELECT * FROM lessons WHERE course_id = ? ORDER BY id", course_id)
        for lesson in lessons:
            lesson["blocks"] = db.blocks(lesson["id"])
            lesson["messages"] = db.rows("SELECT * FROM messages WHERE lesson_id = ? ORDER BY id", lesson["id"])
        return lessons

    def _load_claims(self, course_id: int, inline: bool):
        """Claims taught in this course; the graph's links to claims of other courses are named, not linked."""
        graph = {"claims": [], "edges": []} if inline or self.course["mode"] == "teacher" else db.graph(self.course["profile_id"], datetime.now(timezone.utc).isoformat())
        self.claims = [c for c in graph["claims"] if any(src["course_id"] == course_id for src in c["sources"])]
        self.claim_text = {c["id"]: (c["text"], c["sources"][0]["topic"] if c["sources"] else "") for c in graph["claims"]}
        self.claim_edges = graph["edges"]

    # --- names and links -------------------------------------------------------------------------------------------

    def _assign_names(self):
        taken: set[str] = set()
        self._claim_name(taken, ("course",), "", self.course["topic"])
        for module in dict.fromkeys(c["module"] for c in self.concepts):
            self._claim_name(taken, ("module", module), "Modules", module)
        for c in self.concepts:
            self._claim_name(taken, ("unit", c["id"]), "Units", c["title"])
        self._lesson_names(taken)
        for e in self.errors:
            self._claim_name(taken, ("mistake", e["id"]), "Mistakes", _first_line(e["prompt"], e["kind"]), e["id"])
        for k in self.capstones:
            self._claim_name(taken, ("project", k["id"]), "Projects", k["title"])
        for c in self.claims:
            self._claim_name(taken, ("claim", c["id"]), "Claims", c["text"])
        if self.course["lang"]:
            for word in self._words():
                self._claim_name(taken, ("word", word["lemma"]), "Vocabulary", word["lemma"])

    def _lesson_names(self, taken: set[str]):
        """Interview and placement sit at the course's root; the lessons are numbered, and their cards go with them."""
        n = 0
        for lesson in self.lessons:
            if lesson["phase"] in ("interview", "placement"):
                self._claim_name(taken, ("lesson", lesson["id"]), "", lesson["title"])
            else:
                n += 1
                self._claim_name(taken, ("lesson", lesson["id"]), "Lessons", lesson["title"], n)
            for block in lesson["blocks"]:
                if block["kind"] in CARD_KINDS:
                    self._claim_name(taken, ("card", block["id"]), "Cards", _first_line(block["markdown"], block["kind"]), block["id"])

    def _claim_name(self, taken: set[str], key: tuple, folder: str, title: str, number: int | None = None):
        base = f"{self.root}/{folder}/" if folder else f"{self.root}/"
        name = f"{number} {_name(title)}" if number is not None else _name(title)
        path, n = f"{base}{name}", 1
        # Case-insensitive: the vault may unpack on a filesystem that folds case.
        while path.lower() in taken:
            n += 1
            path = f"{base}{name} ({n})"
        taken.add(path.lower())
        self.names[key] = path

    def link(self, key: tuple, label: str | None = None) -> str:
        path = self.names[key]
        return f"[[{path}|{_name(label)}]]" if label else f"[[{path}]]"

    def maybe_link(self, key: tuple, fallback: str = "") -> str | None:
        """A link to a note that may not exist any more (a module or unit removed by a revision)."""
        return self.link(key) if key in self.names else (fallback or None)

    def embed(self, key: tuple) -> str:
        return f"![[{self.names[key]}]]"

    def put(self, key: tuple, props: dict, body: str):
        self.files[self.names[key] + ".md"] = (_front(props) + "\n" + body.rstrip() + "\n").encode()

    # --- shared pieces ---------------------------------------------------------------------------------------------

    def unit_of_lesson(self, lesson: dict) -> dict | None:
        return next((c for c in self.concepts if c["id"] == lesson["concept_id"]), None)

    def _timeline(self, lesson: dict) -> list[dict]:
        """Blocks and chat in the order they happened; within one second the learner speaks, then cards, then the tutor."""
        if self.course["mode"] == "teacher":
            # A plan is read in the order the teacher set; the revision chat follows it.
            return [*lesson["blocks"], *lesson["messages"]]
        rank = lambda item: 1 if "kind" in item else (0 if item["role"] == "learner" else 2)  # noqa: E731
        items = [*lesson["blocks"], *lesson["messages"]]
        return sorted(items, key=lambda i: (i["created"], rank(i), i["id"]))

    def _limits(self, data: dict) -> str:
        """Where a figure or plot stops matching the real thing, as a line under it."""
        limits = (data.get("teaches") or {}).get("limits")
        return f"*{self.t['limits'].format(_plain(limits))}*\n" if limits else ""

    def _widget_drawing(self, block: dict, data: dict) -> str:
        """A widget's drawing at its starting setting, embedded as a figure's is; nothing for a widget without one."""
        w = data["widget"]
        if "figure" not in w:
            return ""
        svg = widgets.filled(w, [c["start"] for c in w["controls"]])
        if self.inline:
            return f"![{_alt(data.get('alt', ''))}](data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()})\n"
        path = f"{self.root}/attachments/widget-{block['id']}.svg"
        self.files[path] = svg.encode()
        return f"![[{path}]]\n"

    def _widget_text(self, title: str, data: dict) -> str:
        """A widget on paper: its sliders with their ranges, and the readouts at the starting setting."""
        w = data["widget"]
        lines = [f"**{title}**\n"]
        for c in w["controls"]:
            unit = f" {_plain(c['unit'])}" if c["unit"] else ""
            first, last, start = c["values"][0], c["values"][-1], c["values"][c["start"]]
            lines.append(f"- {_plain(c['label'])}: {first:g} – {last:g}{unit} ({self.t['starts_at'].format(f'{start:g}{unit}')})")
        for r, value in zip(w["readouts"], w["states"][widgets.start_index(w)]["readouts"]):
            unit = f" {_plain(r['unit'])}" if r["unit"] else ""
            shown = "—" if value is None else f"{value:.{r['digits']}f}{unit}"
            lines.append(f"- {_plain(r['label'])}: {shown}")
        return "\n".join(lines) + "\n"

    def _block_text(self, lesson: dict, block: dict) -> str:
        kind = block["kind"]
        if kind in CARD_KINDS:
            if self.inline:
                return f"### {self._card_label(block)}\n\n{self._card_body(lesson, block)}\n"
            return self.embed(("card", block["id"]))
        if kind in ("network", "vocab"):
            return ""
        render = {
            "figure": self._figure_text, "plot": self._plot_text, "widget": self._widget_block, "board": self._board_text, "reading": self._reading_text,
            "question": self._question_text, "placement": self._placement_text, "done": self._done_text, "podcast": self._podcast_text,
            "model": self._model_text,
        }.get(kind)
        return render(block) if render else block["markdown"] + "\n"

    def _figure_text(self, block: dict) -> str:
        d = block["data"]
        credits = self._limits(d) + _credits(d.get("credits", []))
        # An animation is printed as its stages, one after the other.
        drawings = d["frames"] if len(d.get("frames", [])) > 1 else [d["svg"]]
        if self.inline:
            caption = " ".join(block["markdown"].split())
            alt = _alt(d.get("alt", ""))
            images = "".join(f"![{alt}](data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()})\n" for svg in drawings)
            return images + (f"*{caption}*\n" if caption else "") + credits
        embeds = ""
        for n, svg in enumerate(drawings):
            path = f"{self.root}/attachments/figure-{block['id']}{f'-{n + 1}' if len(drawings) > 1 else ''}.svg"
            self.files[path] = svg.encode()
            embeds += f"![[{path}]]\n"
        return embeds + (f"*{block['markdown']}*\n" if block["markdown"] else "") + credits

    def _model_text(self, block: dict) -> str:
        """A 3D model as its picture; its alt text when it could not be drawn."""
        d = block["data"]
        picture = model_snapshot.path(Path(d["url"]).stem)
        caption = " ".join(block["markdown"].split()) if self.inline else block["markdown"]
        if not picture.exists():
            shown = f"{_plain(' '.join(d.get('alt', '').split()))}\n"
        elif self.inline:
            shown = f"![{_alt(d.get('alt', ''))}](data:image/png;base64,{base64.b64encode(picture.read_bytes()).decode()})\n"
        else:
            path = f"{self.root}/attachments/model-{block['id']}.png"
            self.files[path] = picture.read_bytes()
            shown = f"![[{path}]]\n"
        return shown + (f"*{caption}*\n" if caption else "") + self._limits(d) + _model_credit(d.get("credit", ""))

    def _plot_text(self, block: dict) -> str:
        d = block["data"]
        png = f"{self.root}/attachments/plot-{block['id']}.png"
        if png in self.files:
            return f"![[{png}]]\n*{block['markdown']}*\n" + self._limits(d)
        return f"**{block['markdown']}**\n\n" + _code(json.dumps(d["spec"], ensure_ascii=False, indent=2), "json") + self._limits(d)

    def _widget_block(self, block: dict) -> str:
        d = block["data"]
        return self._widget_drawing(block, d) + self._widget_text(block["markdown"], d) + self._limits(d)

    def _board_pages(self, block_id: int) -> list[str]:
        """The board's drawings, none when inlining them would pass what the document may carry."""
        pages = self.boards.get(block_id, [])
        if self.inline and pages:
            size = sum(len(svg) for svg in pages)
            pages = pages if size <= self.inline_left else []
            self.inline_left -= len(pages) and size
        return pages

    def _board_text(self, block: dict) -> str:
        """A board at rest, one drawing per page; without drawings, what is written on it."""
        d = block["data"]
        notes = self._limits(d) + _redrawn(d.get("redrawn", []))
        said = _board_said(d)
        title = next((e["alt"] for e in said if e.get("kind") == "title"), "")
        alt = _inert(_alt(title[:300]) or self.t["board"])
        pages = self._board_pages(block["id"])
        if not pages:
            lines = [f"- {_inert(' '.join(e['alt'].split())[:500])}" for e in said[:BOARD_LINES]]
            return f"**{alt}**\n\n" + "\n".join(lines) + "\n" + notes
        if self.inline:
            images = "".join(f"![{alt}](data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()})\n" for svg in pages)
            return images + notes
        embeds = ""
        for n, svg in enumerate(pages):
            path = f"{self.root}/attachments/board-{block['id']}{f'-{n + 1}' if len(pages) > 1 else ''}.svg"
            self.files[path] = svg.encode()
            embeds += f"![[{path}]]\n"
        return embeds + notes

    def _reading_text(self, block: dict) -> str:
        d, t = block["data"], self.t
        gloss = "\n".join(f"- **{g['word']}**: {g['meaning']}" for g in d.get("glossary", []) if "word" in g and "meaning" in g)
        return f"### {d['title']}\n\n{block['markdown']}\n" + (f"\n**{t['glossary']}**\n{gloss}\n" if gloss else "")

    def _question_text(self, block: dict) -> str:
        answer, t = block["data"].get("answer"), self.t
        return f"**{block['markdown']}**\n\n{t['your_answer']}: {answer if answer is not None else t['unanswered']}\n"

    def _placement_text(self, block: dict) -> str:
        d, t = block["data"], self.t
        areas = "".join(f"\n- **{a['title']}**: {t['holds']}: {a['holds'] or '-'}; {t['lacks']}: {a['lacks'] or '-'}" for a in d.get("areas", []))
        return f"**{t['result']}** · {t['level']}: {d.get('level', '')}\n\n{block['markdown']}\n" + (f"{areas}\n" if areas else "")

    def _done_text(self, block: dict) -> str:
        title = "roleplay_finished" if "mistakes" in (block["data"] or {}) else "unit_covered"
        return _callout("success", self.t[title], block["markdown"], folded=False, plain=self.inline)

    def _podcast_text(self, block: dict) -> str:
        lines = "\n".join(f"**{l['speaker']}:** {l['text']}" for l in block["data"].get("lines", []))
        return _callout("quote", f"{self.t['cast']} · {block['markdown']}", lines, plain=self.inline)

    def _card_label(self, block: dict) -> str:
        t, d, kind = self.t, block["data"], block["kind"]
        if d.get("pretest"):
            return t["pretest"]
        if kind == "quiz":
            return t["quick_check"]
        if kind == "exercise":
            return t["exercise"]
        return t["challenge"]

    def _sort_body(self, d: dict) -> list[str]:
        """A sort's items and the learner's placements; unanswered, where each item goes only in a prepared course."""
        t = self.t
        out = [f"- {o['text']}" for o in d["options"]] + ["", "**" + " · ".join(d["categories"]) + "**", ""]
        if d.get("answer") is not None:
            placed, wrong = quiz.placements(d["answer"]), set(d.get("misplaced", []))
            out += [f"- {o['text']} → {placed.get(o['text'], '?')}{' ✗' if o['text'] in wrong else ''}" for o in d["options"]] + [""]
            if d.get("explanation"):
                out.append(f"**{t['explanation']}**: {d['explanation']}")
        elif self.solutions and not self.inline and self.authored:
            out += [f"- {o['text']} → {o['category']}" for o in db.card(d["card_id"])["options"]] + [""]
        else:
            out.append(f"*{t['unanswered']}*")
        return out

    def _quiz_answer(self, d: dict) -> list[str]:
        """The learner's answer and its result; unanswered, the key only in a prepared course."""
        t = self.t
        if d.get("answer") is None:
            if not (self.authored and d.get("answer_key")):
                return [f"*{t['unanswered']}*"]
            return [f"**{t['answer']}**: {d['answer_key']}"] + ([f"**{t['explanation']}**: {d['explanation']}"] if d.get("explanation") else [])
        shown = t["unknown"] if d.get("unknown") else d["answer"]
        sure = "" if d.get("unknown") else f" · {t['sure'].format(round(d.get('confidence', 0) * 100))}"
        out = [f"**{t['your_answer']}**{sure}: {shown}"]
        return out + self._quiz_result(d) if d.get("correct") is not None else out

    def _quiz_result(self, d: dict) -> list[str]:
        t = self.t
        out = [f"**{t['result']}**: {t['right'] if d['correct'] else t['wrong']}", f"**{t['answer']}**: {d.get('answer_key', '')}"]
        if d.get("feedback"):
            out.append(f"**{t['feedback']}**: {d['feedback']}")
        elif d.get("explanation"):
            out.append(f"**{t['explanation']}**: {d['explanation']}")
        return out

    def _quiz_body(self, d: dict) -> list[str]:
        out = []
        if d.get("options"):
            shown = self.solutions and (self.authored or d.get("answer") is not None)
            mark = lambda o: "**" if shown and o == d.get("answer_key") else ""  # noqa: E731
            out += [f"- {mark(o)}{o}{mark(o)}" for o in d["options"]] + [""]
        return out + (self._quiz_answer(d) if self.solutions else [""])

    def _exercise_files(self, block: dict, d: dict) -> list[str]:
        """The exercise's files, linked to copies kept with the vault where the workspace still has them."""
        out = []
        for path in d.get("files", []):
            kept = f"{self.root}/attachments/exercise-{block['id']}/{path}"
            content = None if self.inline or not self.workspace.exists() else course_files.read_text(self.workspace, path)
            if content is not None:
                self.files[kept] = content.encode()
                out.append(f"- [[{kept}|{_name(path)}]]")
            else:
                out.append(f"- `{path}`")
        return out

    def _task_body(self, block: dict, d: dict) -> list[str]:
        t, out = self.t, []
        if d.get("comparison"):
            for n, side in enumerate(("left", "right"), start=1):
                out += [f"**{t['solution_n'].format(n)}**", "", d["comparison"][side], ""]
            out += [d["comparison"]["question"], ""]
        if d.get("helper"):
            out += [_callout("info", t["helper"], d["helper"], plain=self.inline), ""]
        if block["kind"] == "exercise":
            out += self._exercise_body(block, d)
        return out + self._worked(d) if self.solutions else out

    def _exercise_body(self, block: dict, d: dict) -> list[str]:
        t = self.t
        out = [f"**{t['run']}**: `{d.get('run', '')}`", f"**{t['files']}**:", *self._exercise_files(block, d)]
        if self.solutions and d.get("last_run"):
            out += ["", f"**{t['output']}** (exit {d['last_run'].get('exit_code')})", _code(d["last_run"].get("output", ""))]
        return out

    def _worked(self, d: dict) -> list[str]:
        """The learner's attempts, the hints given and the solution."""
        t, out = self.t, []
        if d.get("attempts"):
            out += ["", f"**{t['attempts']}**"] + [f"{i + 1}. {a}" for i, a in enumerate(d["attempts"])]
        if d.get("hints"):
            out += ["", f"**{t['hints']}**"] + [f"- {h}" for h in d["hints"]]
        if d.get("solution"):
            out += ["", _callout("solution", t["solution"], d["solution"], plain=self.inline)]
        return out

    def _card_body(self, lesson: dict, block: dict) -> str:
        d, kind = block["data"], block["kind"]
        out = [block["markdown"], ""]
        if kind == "quiz" and d.get("kind") == "sort":
            out += self._sort_body(d)
        elif kind == "quiz":
            out += self._quiz_body(d)
        else:
            out += self._task_body(block, d)
        mine = [e for e in self.errors if e.get("card_id") and self.by_card.get(e["card_id"], {}).get("id") == block["id"]]
        if mine and not self.inline:
            out += ["", f"**{self.t['mistakes']}**: " + ", ".join(self.link(("mistake", e["id"])) for e in mine)]
        return "\n".join(out)

    def _card_props(self, lesson: dict, block: dict) -> dict:
        d, kind = block["data"], block["kind"]
        unit = self.unit_of_lesson(lesson)
        props = {
            "type": "card", "id": block["id"], "kind": kind,
            "course": self.link(("course",)), "lesson": self.link(("lesson", lesson["id"])),
            "unit": self.link(("unit", unit["id"])) if unit else None,
            "pretest": bool(d.get("pretest")), "milestone": bool(d.get("milestone")),
            "created": block["created"], "tags": ["wise-scholar/card", f"wise-scholar/{kind}"],
        }
        if kind == "quiz":
            props.update({
                "answered": d.get("answer") is not None, "correct": d.get("correct"),
                "confidence": d.get("confidence"), "confident_miss": d.get("confident_miss"), "unknown": bool(d.get("unknown")),
            })
        else:
            props.update({
                "solved": bool(d.get("solved")), "gave_up": bool(d.get("gave_up")), "hints": len(d.get("hints", [])),
                "attempts": len(d.get("attempts", [])), "writing": bool(d.get("writing")), "teachback": bool(d.get("teachback")),
            })
        return props

    def _words(self) -> list[dict]:
        return db.rows(
            "SELECT lemma, state, source, exposures FROM vocab_knowledge WHERE profile_id = ? AND lang = ? ORDER BY lemma",
            self.course["profile_id"], self.course["lang"],
        )

    # --- notes -----------------------------------------------------------------------------------------------------

    def _lesson_notes(self) -> None:
        t = self.t
        for lesson in self.lessons:
            unit = self.unit_of_lesson(lesson)
            for block in (b for b in lesson["blocks"] if b["kind"] in CARD_KINDS):
                self.put(("card", block["id"]), self._card_props(lesson, block), self._card_body(lesson, block))
            body = self.lesson_text(lesson)
            opening = lesson["phase"] in ("interview", "placement")
            heading = t[lesson["phase"]] if opening else lesson["title"]
            self.put(("lesson", lesson["id"]), self._lesson_props(lesson, unit), f"# {heading}\n\n" + ("" if opening else f"{t['course']}: {self.link(('course',))}\n\n") + "\n".join(body))

    def _lesson_props(self, lesson: dict, unit: dict | None) -> dict:
        return {
            "type": "lesson", "id": lesson["id"], "phase": lesson["phase"], "course": self.link(("course",)),
            "unit": self.link(("unit", unit["id"])) if unit else None,
            "started": lesson["blocks"][0]["created"] if lesson["blocks"] else None,
            "finished": any(b["kind"] == "done" for b in lesson["blocks"]),
            "tags": ["wise-scholar/lesson"],
        }

    def _mistake_notes(self) -> None:
        t = self.t
        for e in self.errors:
            card = self.cards.get(e.get("card_id"))
            block = self.by_card.get(e.get("card_id"))
            props = {
                "type": "mistake", "id": e["id"], "kind": e["kind"], "course": self.link(("course",)),
                "unit": self.maybe_link(("unit", card["concept_id"])) if card else None,
                "card": self.link(("card", block["id"])) if block else None,
                "resolved": bool(e["resolved"]), "pinned": bool(e["pinned"]), "created": e["created"],
                "tags": ["wise-scholar/mistake"] + (["wise-scholar/resolved"] if e["resolved"] else []),
            }
            body = [e["prompt"], "", f"**{t['said']}**: {e['said']}", f"**{t['correct']}**: {e['correct']}"]
            if e["explanation"]:
                body.append(f"**{t['explanation']}**: {e['explanation']}")
            if e["misconception"]:
                body.append(f"**{t['belief']}**: {e['misconception']}")
            if e["note"]:
                body += ["", _callout("note", t["note"], e["note"], folded=False)]
            self.put(("mistake", e["id"]), props, "\n".join(body))

    def _project_notes(self) -> None:
        t = self.t
        for k in self.capstones:
            props = {
                "type": "project", "id": k["id"], "course": self.link(("course",)), "module": self.maybe_link(("module", k["module"])),
                "done": k["done"], "milestones": len(k["milestones"]), "tags": ["wise-scholar/project"],
            }
            lines = [k["brief"], "", f"**{t['milestones']}**"]
            for m in k["milestones"]:
                lines.append(f"- [{'x' if m['done'] else ' '}] {self.maybe_link(('unit', m['concept_id']), m['concept'])}: {m['deliverable']}")
            self.put(("project", k["id"]), props, "\n".join(lines))

    def _unit_notes(self) -> None:
        for index, c in enumerate(self.concepts):
            earlier = self.concepts[index - 1] if index else None
            mistakes = [e for e in self.errors if (self.cards.get(e.get("card_id")) or {}).get("concept_id") == c["id"]]
            props = {
                "type": "unit", "id": c["id"], "course": self.link(("course",)), "module": self.link(("module", c["module"])),
                "position": index + 1, "known": bool(c["known"]),
                "mastery": round(c["mastery"], 2) if c["mastery"] is not None else None,
                "builds_on": self.link(("unit", earlier["id"])) if earlier else None,
                "mistakes": len(mistakes), "tags": ["wise-scholar/unit"] + (["wise-scholar/placed-out"] if c["known"] else []),
            }
            lines = [f"# {c['title']}", "", *self._unit_standing(c, earlier), *self._unit_lists(c, mistakes), *self._flashcards(c)]
            self.put(("unit", c["id"]), props, "\n".join(lines))

    def _unit_standing(self, c: dict, earlier: dict | None) -> list[str]:
        """Placed out or the mastery reached, and the unit it builds on."""
        t, lines = self.t, []
        if c["known"]:
            lines.append(f"*{t['placed_out']}*")
        elif c["mastery"] is not None:
            lines.append(f"**{t['mastery']}**: {round(c['mastery'] * 100)}%")
        if earlier:
            lines.append(f"**{t['builds_on']}**: {self.link(('unit', earlier['id']))}")
        return lines

    def _unit_lists(self, c: dict, mistakes: list[dict]) -> list[str]:
        """The unit's lessons, cards with their outcome, mistakes and the claims it taught."""
        t = self.t
        lessons = [l for l in self.lessons if l["concept_id"] == c["id"]]
        cards = [b for l in lessons for b in l["blocks"] if b["kind"] in CARD_KINDS]
        taught = [k for k in self.claims if any(src["concept_id"] == c["id"] for src in k["sources"])]
        return [
            *_list(f"## {t['lessons']}", [f"- {self.link(('lesson', l['id']))}" for l in lessons]),
            *_list(f"## {t['cards']}", [f"- {self.link(('card', b['id']))} · {self._outcome(b)}" for b in cards]),
            *_list(f"## {t['mistakes']}", [f"- {self.link(('mistake', e['id']))}" for e in mistakes]),
            *_list(f"## {t['claims']}", [f"- {self.link(('claim', k['id']))} · {t[k['state']]}" for k in taught]),
        ]

    def _module_notes(self) -> None:
        t = self.t
        for module in dict.fromkeys(c["module"] for c in self.concepts):
            units = [c for c in self.concepts if c["module"] == module]
            projects = [k for k in self.capstones if k["module"] == module]
            props = {"type": "module", "course": self.link(("course",)), "units": len(units), "tags": ["wise-scholar/module"]}
            lines = [f"# {module}", ""] + [f"- {self.link(('unit', c['id']))}" + (f" · *{t['placed_out']}*" if c["known"] else "") for c in units]
            if projects:
                lines += ["", f"## {t['projects']}"] + [f"- {self.link(('project', k['id']))}" for k in projects]
            self.put(("module", module), props, "\n".join(lines))

    def build(self) -> dict[str, bytes]:
        self._lesson_notes()
        self._mistake_notes()
        self._project_notes()
        self._unit_notes()
        self._module_notes()
        if self.course["lang"]:
            self._word_notes()

        self._claim_notes()
        self._course_note()
        self._canvas()
        return self.files

    def lesson_text(self, lesson: dict, chat: bool = True, kinds: tuple[str, ...] | None = None) -> list[str]:
        """The lesson's blocks (and chat) in order, as Markdown pieces; kinds limits the blocks included."""
        t, body = self.t, []
        for item in self._timeline(lesson):
            if "kind" in item:
                if kinds is None or item["kind"] in kinds:
                    body.append(_unlink_parts(self._block_text(lesson, item)))
            elif chat:
                who = t["you"] if item["role"] == "learner" else t["tutor"]
                body.append(_callout("quote", who, _unlink_parts(item["text"]), folded=item["role"] == "tutor", plain=self.inline))
        return body

    def _outcome(self, block: dict) -> str:
        t, d = self.t, block["data"]
        if block["kind"] == "quiz":
            if d.get("correct") is None:
                return t["unanswered"]
            return t["right"] if d["correct"] else t["wrong"]
        return t["solved"] if d.get("solved") else t["gave_up"] if d.get("gave_up") else t["open"]

    def _met(self, card: dict) -> bool:
        """Whether the learner answered the card or saved its word from a reading; coming due does not show its key."""
        return self.authored or bool(card["answered"]) or card["id"] in self.answered or bool(card["vocab"] and card["due"])

    def _flashcards(self, concept: dict) -> list[str]:
        """The unit's scheduled quiz cards the learner has met, in the Spaced Repetition plugin's multi-line form; a copy,
        scheduling stays here."""
        return self._card_lines(self._shown(self._scheduled("concept_id = ?", concept["id"])))

    def _word_flashcards(self) -> list[str]:
        """The words saved outside a unit, as the course's flashcards; a word already in a unit's flashcards stays there."""
        in_units = {c["lemma"] for u in self.concepts for c in self._shown(self._scheduled("concept_id = ?", u["id"])) if c["vocab"]}
        words = self._shown(self._scheduled("course_id = ? AND concept_id IS NULL AND vocab = 1", self.course["id"]))
        return self._card_lines([c for c in words if c["lemma"] not in in_units])

    @staticmethod
    def _scheduled(where: str, *args) -> list[dict]:
        return db.rows(
            "SELECT id, parent_id, question, answer_key, kind, options, vocab, lemma, due, EXISTS (SELECT 1 FROM answers a WHERE a.card_id = cards.id) AS answered "
            f"FROM cards WHERE {where} AND scheduled = 1 ORDER BY id", *args,
        )

    def _shown(self, scheduled: list[dict]) -> list[dict]:
        """The cards the learner has met; a card split into parts gives way to them once one of its parts is shown."""
        parent = {c["id"]: c["parent_id"] for c in scheduled}
        met = [c for c in scheduled if c["answer_key"].strip() and self._met(c)]
        split = set()
        for c in met:
            up = c["parent_id"]
            while up and up not in split:
                split.add(up)
                up = parent.get(up)
        return [c for c in met if c["id"] not in split]

    def _card_lines(self, cards: list[dict]) -> list[str]:
        if not cards:
            return []
        # The plugin ends a card at a blank line and reads a lone "?" as the separator: neither may appear inside a side.
        side = lambda text: "\n".join(line if line.strip() != "?" else "? " for line in text.strip().splitlines() if line.strip())  # noqa: E731
        lines = ["", f"## {self.t['flashcards']}", "", "#flashcards"]
        for c in cards:
            question = side(c["question"])
            answer = c["answer_key"]
            if c["kind"] == "choice":
                question += "\n" + "\n".join(f"- {o}" for o in json.loads(c["options"]))
            elif c["kind"] == "sort":
                items = json.loads(c["options"])
                question += "\n" + "\n".join(f"- {o['text']}" for o in items) + "\n" + " · ".join(json.loads(answer))
                answer = "\n".join(f"{o['text']} → {o['category']}" for o in items)
            lines += ["", question, "?", side(answer)]
        return lines

    def _word_notes(self):
        t = self.t
        readings = [(l, b) for l in self.lessons for b in l["blocks"] if b["kind"] == "reading"]
        for w in self._words():
            seen = [(l, b) for l, b in readings if re.search(rf"(?<!\w){re.escape(w['lemma'])}(?!\w)", b["markdown"], re.IGNORECASE)]
            props = {
                "type": "word", "lemma": w["lemma"], "lang": self.course["lang"], "state": w["state"], "source": w["source"],
                "exposures": w["exposures"], "course": self.link(("course",)), "tags": ["wise-scholar/word", f"wise-scholar/{w['state']}"],
            }
            lines = [f"# {w['lemma']}", "", f"**{t[w['state']] if w['state'] in t else w['state']}** · {w['exposures']}×"]
            if seen:
                lines += ["", f"## {t['seen_in']}"] + [f"- {self.link(('lesson', l['id']))} · {b['data'].get('title', '')}" for l, b in seen]
            self.put(("word", w["lemma"]), props, "\n".join(lines))

    def _claim_ref(self, claim_id: int) -> str:
        if ("claim", claim_id) in self.names:
            return self.link(("claim", claim_id))
        text, topic = self.claim_text[claim_id]
        return f"{text} ({topic})"

    def _claim_notes(self):
        t = self.t
        for c in self.claims:
            mine = [e for e in self.claim_edges if c["id"] in (e["from_id"], e["to_id"])]
            props = {
                "type": "claim", "id": c["id"], "state": c["state"], "course": self.link(("course",)),
                "lessons": [self.link(("lesson", src["id"])) for src in c["sources"] if ("lesson", src["id"]) in self.names],
                "tags": ["wise-scholar/claim", f"wise-scholar/{c['state']}"],
            }
            lines = [c["text"], "", f"*{t[c['state']]}*", *self._claim_links(c["id"], mine)]
            taught = [src for src in c["sources"] if ("lesson", src["id"]) in self.names]
            lines += _list(f"**{t['taught_in']}**", [f"- {self.link(('lesson', src['id']))}" for src in taught])
            checked = [e for e in c["evidence"] if ("card", e["block_id"]) in self.names]
            lines += _list(f"**{t['checked_by']}**", [f"- {self.link(('card', e['block_id']))} · {self._verdict(e['verdict'])}" for e in checked])
            self.put(("claim", c["id"]), props, "\n".join(lines))

    def _claim_links(self, claim_id: int, mine: list[dict]) -> list[str]:
        """The claims this one follows from, leads to, is grounded by, grounds and contrasts with."""
        t, lines = self.t, []
        for heading, kind, side in (
            ("follows_from", "follows", "to_id"), ("leads_to", "follows", "from_id"),
            ("grounded_by", "supports", "to_id"), ("grounds", "supports", "from_id"),
        ):
            other = "from_id" if side == "to_id" else "to_id"
            found = [e[other] for e in mine if e["kind"] == kind and e[side] == claim_id]
            lines += _list(f"**{t[heading]}**", [f"- {self._claim_ref(i)}" for i in found])
        contrasts = [e["to_id"] if e["from_id"] == claim_id else e["from_id"] for e in mine if e["kind"] == "contrasts"]
        return lines + _list(f"**{t['contrasts']}**", [f"- {self._claim_ref(i)}" for i in contrasts])

    def _verdict(self, verdict: str | None) -> str:
        t = self.t
        return t["right"] if verdict == "held" else t["wrong"] if verdict else t["open"]

    def _course_note(self):
        t, c = self.t, self.course
        props = {
            "type": "course", "id": c["id"], "topic": c["topic"], "mechanism": c["mechanism"], "level": c["level"], "lang": c["lang"],
            "hours": c["hours"], "exported": datetime.now(timezone.utc).isoformat(timespec="seconds"), "tags": ["wise-scholar/course"],
        }
        lines = [f"# {c['topic']}", ""]
        if c["details"]:
            lines += [f"**{t['scope']}**: {c['details']}"]
        if c["hours"]:
            lines += [t["hours"].format(c["hours"])]
        if c["level"]:
            lines += [f"**{t['level']}**: {c['level']}"]
        opening = [l for l in self.lessons if l["phase"] in ("interview", "placement")]
        lines += [""] + [f"- {self.link(('lesson', l['id']))}" for l in opening]
        words = self._word_flashcards() if c["lang"] else []
        self.put(("course",), props, "\n".join(lines + self._course_map() + self._course_lists() + words))

    def _course_map(self) -> list[str]:
        """The canvas, then each module with its units and how far each got."""
        t = self.t
        lines = ["", f"## {t['map']}", "", f"![[{self.root}/{_name(t['map'])}.canvas]]"]
        for module in dict.fromkeys(x["module"] for x in self.concepts):
            lines += ["", f"### {self.link(('module', module), module)}"]
            for u in (x for x in self.concepts if x["module"] == module):
                mark = t["placed_out"] if u["known"] else f"{round(u['mastery'] * 100)}%" if u["mastery"] is not None else "–"
                lines.append(f"- {self.link(('unit', u['id']))} · {mark}")
        return lines

    def _course_lists(self) -> list[str]:
        """The course's projects, mistakes, claims, lessons outside the map, and words."""
        t = self.t
        extras = [l for l in self.lessons if l["concept_id"] is None and l["phase"] not in ("interview", "placement")]
        words = self._words() if self.course["lang"] else []
        return [
            *_list(f"## {t['projects']}", [f"- {self.link(('project', k['id']))}" for k in self.capstones]),
            *_list(f"## {t['mistakes']}", [f"- {self.link(('mistake', e['id']))}" for e in self.errors]),
            *_list(f"## {t['claims']}", [f"- {self.link(('claim', k['id']))} · {t[k['state']]}" for k in self.claims]),
            *_list(f"## {t['lessons']}", [f"- {self.link(('lesson', l['id']))}" for l in extras]),
            *_list(f"## {t['words']}", [f"- {self.link(('word', w['lemma']))}" for w in words]),
        ]

    def _canvas(self):
        """The map as an Obsidian canvas: one column per module, its units below, projects beside the module."""
        nodes, edges = [], []
        w, h = NODE
        gx, gy = GAP
        for col, module in enumerate(dict.fromkeys(c["module"] for c in self.concepts)):
            x = col * (w + gx)
            nodes.append({"id": f"module-{col}", "type": "text", "text": f"**{module}**", "x": x, "y": 0, "width": w, "height": h})
            units = [c for c in self.concepts if c["module"] == module]
            for row, u in enumerate(units):
                nodes.append({"id": f"unit-{u['id']}", "type": "file", "file": self.names[("unit", u["id"])] + ".md",
                              "x": x, "y": (row + 1) * (h + gy), "width": w, "height": h,
                              **({"color": "4"} if u["known"] else {})})
                above = f"unit-{units[row - 1]['id']}" if row else f"module-{col}"
                edges.append({"id": f"e-{u['id']}", "fromNode": above, "toNode": f"unit-{u['id']}", "fromSide": "bottom", "toSide": "top"})
            for k in (k for k in self.capstones if k["module"] == module):
                nodes.append({"id": f"project-{k['id']}", "type": "file", "file": self.names[("project", k["id"])] + ".md",
                              "x": x, "y": -(h + gy), "width": w, "height": h, "color": "6"})
                edges.append({"id": f"ep-{k['id']}", "fromNode": f"module-{col}", "toNode": f"project-{k['id']}", "fromSide": "top", "toSide": "bottom"})
        self.files[f"{self.root}/{_name(self.t['map'])}.canvas"] = json.dumps({"nodes": nodes, "edges": edges}, ensure_ascii=False, indent=1).encode()


def export(course_id: int, plots: dict[int, bytes] | None = None, boards: dict[int, list[str]] | None = None) -> bytes:
    """The zip the learner downloads: unpack it into any vault. plots: PNGs by block id, rendered by the caller;
    boards: as for Vault."""
    vault = Vault(course_id, boards=boards)
    for block_id, png in (plots or {}).items():
        vault.files[f"{vault.root}/attachments/plot-{block_id}.png"] = png
    files = vault.build()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path, content in sorted(files.items()):
            z.writestr(path, content)
    return buf.getvalue()


def plot_blocks(course_id: int) -> list[int]:
    return [b["id"] for b in db.rows(
        "SELECT b.id FROM blocks b JOIN lessons l ON l.id = b.lesson_id WHERE l.course_id = ? AND b.kind = 'plot' ORDER BY b.id", course_id
    )]


def board_blocks(course_id: int, lesson_id: int | None = None) -> list[int]:
    return [b["id"] for b in db.rows(
        "SELECT b.id FROM blocks b JOIN lessons l ON l.id = b.lesson_id WHERE l.course_id = ? AND b.kind = 'board' "
        "AND (? IS NULL OR l.id = ?) ORDER BY b.id", course_id, lesson_id, lesson_id,
    )]


async def board_pages(block_ids: list[int], seconds: float = EXPORT_SECONDS, most: int = EXPORT_BOARDS) -> dict[int, list[str]]:
    """Each board's pages as clean SVG, drawn by wise-board within the export's budget: the first `most` boards, while
    `seconds` last. A board it cannot draw in full, one past the budget, or every board when it is not installed is
    left out and exported as its text."""
    if not block_ids or not wiseboard.available():
        return {}
    deadline, out = time.monotonic() + seconds, {}
    for n, block_id in enumerate(block_ids):
        if n >= most or time.monotonic() >= deadline:
            log.warning("%d boards exported as their text: over the export's budget", len(block_ids) - n)
            break
        doc = (db.block(block_id) or {}).get("data", {}).get("doc")
        try:
            out[block_id] = [figures.clean(svg, limit=wiseboard.MAX_LINE) for svg in await wiseboard.svg_pages(doc, deadline)]
        except (wiseboard.BoardError, ValueError) as e:
            log.warning("board %s exported as its text: %s", block_id, e)
    return out
