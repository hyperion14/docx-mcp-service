"""BHK Format Converter for DOCX Generation.

Converts Markdown text to BHK-formatted Word documents without Markdown syntax.

Two modes, chosen automatically from the template:

* **Formatvorlagen V2** (template contains the style ``Randzahl``, e.g. ``templates/BHK_Referenz.docx``):
  Markdown is mapped onto the BHK paragraph styles so that Word numbers everything itself:

  ============================  ==========================================================
  Markdown                      Formatvorlage (style ID)
  ============================  ==========================================================
  ``#`` … ``#######``           Überschrift 1–7 → I. / 1. / a. / aa. / i. / (1) / (a)
  first paragraph after heading Erster Absatz (``ErsterAbsatz``)
  paragraph                     Textkörper (``Textkrper``)
  ``- item``                    Aufzählungszeichen (2)
  ``1) item``                   Listennummer (2) → 1.) / a.), every block starts at 1.)
  ``1. long paragraph``         Randzahl → 1. 2. 3. (runs through the document);
                                short ``1.`` lists become Listennummer
  further paragraph in an item  Listenfortsetzung (2)
  ``> quote``                   Zitat
  ============================  ==========================================================

  Manual numbers typed into headings (``## 1. Zuständigkeit``) are removed, otherwise Word would show
  “1. 1. Zuständigkeit”. If the template contains a paragraph ``{{text}}`` (letterhead template), the
  content is inserted there and the placeholder is removed.

* **Legacy** (older templates such as ``bhk-base.docx``): everything as ``BHK_Standard`` paragraphs,
  headings bold, list markers as text (previous behaviour).
"""
import logging
import re
from typing import Optional, Dict, Any, List

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, Inches
from docx.text.paragraph import Paragraph

logger = logging.getLogger(__name__)

try:
    import mistune
    HAS_MISTUNE = True
except ImportError:
    HAS_MISTUNE = False
    logger.warning("mistune not installed - BHK formatting will be limited")


# Style IDs of the V2 template (German Word style IDs; display names are the English built-ins)
S_TEXT = "Textkrper"
S_FIRST = "ErsterAbsatz"
S_RANDZAHL = "Randzahl"
S_BULLET = ("Aufzhlungszeichen", "Aufzhlungszeichen2")
S_NUMBER = ("Listennummer", "Listennummer2")
S_CONTINUE = {"bullet": ("Listenfortsetzung", "Listenfortsetzung"),
              "number": ("Listenfortsetzung2", "Listenfortsetzung2"),
              "randzahl": ("Listenfortsetzung", "Listenfortsetzung")}
S_QUOTE = "Zitat"
MAX_HEADING = 7
PLACEHOLDER = "{{text}}"

# Manual outline numbers at the start of a heading: "I.", "1.", "a.", "aa.", "iv.", "1)", "(1)", "(a)", "A."
MANUAL_NUMBER_RE = re.compile(
    r"^\s*(?:\(\s*(?:\d{1,3}|[a-z]{1,2}|[ivxlc]{1,6})\s*\)|(?:[IVXLC]{1,6}|\d{1,3}(?:\.\d{1,3})*|[a-z]{1,2}|[ivxlc]{1,6}|[A-Z])[.)])\s+")

# A "1." list counts as Randzahl list when its items are paragraphs rather than short entries
RANDZAHL_MIN_AVG_CHARS = 120


def strip_manual_number(text: str) -> str:
    """Remove a manual outline number at the start of a heading ("II. Würdigung" -> "Würdigung")."""
    stripped = MANUAL_NUMBER_RE.sub("", text, count=1)
    return stripped if stripped.strip() else text


class BHKFormatter:
    """Converts Markdown to BHK-formatted DOCX."""

    def __init__(self, template_path: Optional[str] = None):
        """Initialize BHK Formatter.

        Args:
            template_path: Path to the BHK template DOCX (V2 reference template or legacy template)
        """
        self.template_path = template_path
        self.doc = None
        self.anchor = None
        self.v2 = False
        self.style_ids = set()
        self._after_heading = True

    # ------------------------------------------------------------------ entry
    def convert_to_docx(self, doc: Document, markdown_text: str) -> None:
        """Convert Markdown text to BHK-formatted DOCX.

        Args:
            doc: Document object to populate
            markdown_text: Markdown-formatted text
        """
        self.doc = doc
        self.style_ids = {s.get(qn("w:styleId")) for s in doc.styles.element.findall(qn("w:style"))}
        self.v2 = S_RANDZAHL in self.style_ids and "berschrift1" in self.style_ids
        self.anchor = self._find_placeholder(doc)
        self._after_heading = True
        logger.info("BHK formatter mode: %s", "Formatvorlagen V2" if self.v2 else "legacy BHK_Standard")

        try:
            if not HAS_MISTUNE:
                logger.warning("Using fallback converter (mistune not available)")
                self._convert_simple(doc, markdown_text)
            else:
                try:
                    md = mistune.create_markdown(renderer='ast')
                    ast = md(markdown_text)
                    self._process_nodes(doc, ast)
                except Exception as e:  # noqa: BLE001 – keep service answering
                    logger.error(f"Markdown parsing failed: {e}", exc_info=True)
                    self._convert_simple(doc, markdown_text)
        finally:
            self._finish(doc)

    # -------------------------------------------------------------- placement
    @staticmethod
    def _find_placeholder(doc: Document) -> Optional[Paragraph]:
        for p in doc.paragraphs:
            if PLACEHOLDER in p.text:
                return p
        return None

    def _finish(self, doc: Document) -> None:
        """Remove the placeholder paragraph or the template's single empty start paragraph."""
        if self.anchor is not None:
            self.anchor._p.getparent().remove(self.anchor._p)
            self.anchor = None
            return
        body = doc.element.body
        paras = body.findall(qn("w:p"))
        if paras:
            first = paras[0]
            if not "".join(first.itertext()).strip() and first.getnext() is not None \
                    and first.getnext().tag == qn("w:p") and first.find(".//" + qn("w:drawing")) is None \
                    and first.find(".//" + qn("w:sectPr")) is None:
                body.remove(first)

    def _new_para(self, style_id: Optional[str] = None) -> Paragraph:
        """Add a paragraph at the placeholder (if any) or at the end, with a style set by its ID."""
        if self.anchor is not None:
            para = self.anchor.insert_paragraph_before()
        else:
            para = self.doc.add_paragraph()
        if style_id:
            self._set_style_id(para, style_id)
        return para

    def _set_style_id(self, para: Paragraph, style_id: str) -> None:
        if style_id not in self.style_ids:
            style_id = S_TEXT if S_TEXT in self.style_ids else None
        if not style_id:
            return
        ppr = para._p.get_or_add_pPr()
        ps = ppr.find(qn("w:pStyle"))
        if ps is None:
            ps = OxmlElement("w:pStyle")
            ppr.insert(0, ps)
        ps.set(qn("w:val"), style_id)

    def _set_numpr(self, para: Paragraph, ilvl: Optional[int] = None, num_id: Optional[int] = None) -> None:
        """numPr directly after pStyle (schema order)."""
        ppr = para._p.get_or_add_pPr()
        old = ppr.find(qn("w:numPr"))
        if old is not None:
            ppr.remove(old)
        numpr = OxmlElement("w:numPr")
        if ilvl is not None:
            el = OxmlElement("w:ilvl")
            el.set(qn("w:val"), str(ilvl))
            numpr.append(el)
        if num_id is not None:
            el = OxmlElement("w:numId")
            el.set(qn("w:val"), str(num_id))
            numpr.append(el)
        ps = ppr.find(qn("w:pStyle"))
        if ps is not None:
            ps.addnext(numpr)
        else:
            ppr.insert(0, numpr)

    def _restart_num(self, style_id: str, start: int = 1) -> Optional[int]:
        """New list instance of the style's list with startOverride (= Word „Neu beginnen mit 1")."""
        st = next((s for s in self.doc.styles.element.findall(qn("w:style"))
                   if s.get(qn("w:styleId")) == style_id), None)
        if st is None:
            return None
        num_id_el = st.find(".//" + qn("w:numId"))
        if num_id_el is None:
            return None
        numbering = self.doc.part.numbering_part.element
        nums = numbering.findall(qn("w:num"))
        base = next((n for n in nums if n.get(qn("w:numId")) == num_id_el.get(qn("w:val"))), None)
        if base is None:
            return None
        new_id = max(int(n.get(qn("w:numId"))) for n in nums) + 1
        num = OxmlElement("w:num")
        num.set(qn("w:numId"), str(new_id))
        abs_el = OxmlElement("w:abstractNumId")
        abs_el.set(qn("w:val"), base.find(qn("w:abstractNumId")).get(qn("w:val")))
        num.append(abs_el)
        ov = OxmlElement("w:lvlOverride")
        ov.set(qn("w:ilvl"), "0")
        so = OxmlElement("w:startOverride")
        so.set(qn("w:val"), str(start))
        ov.append(so)
        num.append(ov)
        numbering.append(num)
        return new_id

    # ------------------------------------------------------------- AST walk
    def _process_nodes(self, doc: Document, nodes: List[Dict[str, Any]]) -> None:
        """Process AST nodes and add to document."""
        for node in nodes:
            node_type = node.get('type', '')

            if node_type == 'heading':
                self._process_heading(doc, node)
            elif node_type == 'list':
                self._process_list(doc, node)
            elif node_type == 'paragraph':
                self._process_paragraph(doc, node)
            elif node_type == 'block_quote':
                self._process_quote(doc, node)
            elif node_type == 'thematic_break':
                # Ignore --- separators (common in Markdown)
                pass
            elif node_type == 'block_code':
                self._process_code_block(doc, node)
            elif node_type == 'blank_line':
                pass
            else:
                logger.debug(f"Unhandled node type: {node_type}")

    def _process_heading(self, doc: Document, node: Dict[str, Any]) -> None:
        level = node.get('attrs', {}).get('level', 1)
        children = node.get('children', [])

        if self.v2:
            children = self._strip_heading_number(children)
            para = self._new_para("berschrift%d" % min(level, MAX_HEADING))
            self._apply_inline_formatting(para, children)
            self._after_heading = True
            return

        # Legacy: BHK_Standard paragraph, bold, manual numbering kept
        para = self._new_para()
        self._apply_inline_formatting(para, children)
        for run in para.runs:
            if not run.bold:
                run.bold = True
        self._apply_bhk_style(para)
        para.paragraph_format.space_after = Pt(6)

    @staticmethod
    def _strip_heading_number(children: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if children and children[0].get('type') == 'text':
            first = dict(children[0])
            first['raw'] = strip_manual_number(first.get('raw', ''))
            return [first] + list(children[1:])
        return children

    def _list_kind(self, node: Dict[str, Any]) -> str:
        if not node.get('attrs', {}).get('ordered', False):
            return "bullet"
        if node.get('bullet') == ')':
            return "number"
        items = [c for c in node.get('children', []) if c.get('type') == 'list_item']
        if not items:
            return "number"
        multi = any(sum(1 for ch in it.get('children', []) if ch.get('type') == 'paragraph') > 1
                    for it in items)
        avg = sum(len(self._extract_text(it.get('children', []))) for it in items) / len(items)
        return "randzahl" if (multi or avg >= RANDZAHL_MIN_AVG_CHARS) else "number"

    def _process_list(self, doc: Document, node: Dict[str, Any], depth: int = 0,
                      kind: Optional[str] = None, parent_num_id: Optional[int] = None) -> None:
        if not self.v2:
            self._process_list_legacy(doc, node, depth)
            return

        is_ordered = node.get('attrs', {}).get('ordered', False)
        if kind is None or (kind == "bullet") != (not is_ordered):
            kind = self._list_kind(node)
        lvl = min(depth, 1)
        restart_id = None
        if kind == "number" and depth == 0:
            restart_id = self._restart_num(S_NUMBER[0], node.get('attrs', {}).get('start', 1))
        elif kind == "number":
            restart_id = parent_num_id   # a.) zählt in der Listeninstanz des übergeordneten 1.)

        for item in node.get('children', []):
            if item.get('type') != 'list_item':
                continue
            first = True
            for child in item.get('children', []):
                ctype = child.get('type')
                if ctype == 'list':
                    sub_kind = "randzahl" if kind == "randzahl" and child.get('attrs', {}).get('ordered') \
                        else None
                    self._process_list(doc, child, depth + 1, sub_kind,
                                       restart_id if kind == "number" else None)
                    continue
                if ctype == 'blank_line':
                    continue
                if first:
                    if kind == "randzahl":
                        para = self._new_para(S_RANDZAHL)
                        if depth > 0:
                            self._set_numpr(para, ilvl=depth)
                    elif kind == "number":
                        para = self._new_para(S_NUMBER[lvl])
                        if restart_id is not None:
                            self._set_numpr(para, ilvl=lvl, num_id=restart_id)
                    else:
                        para = self._new_para(S_BULLET[lvl])
                    first = False
                else:
                    para = self._new_para(S_CONTINUE[kind][lvl])
                inline = child.get('children', []) if ctype in ('paragraph', 'block_text') else [child]
                self._apply_inline_formatting(para, inline)
        self._after_heading = False

    def _process_list_legacy(self, doc: Document, node: Dict[str, Any], depth: int = 0) -> None:
        """Legacy: BHK_Standard paragraphs with bullet markers (•) or typed numbers."""
        children = node.get('children', [])
        is_ordered = node.get('attrs', {}).get('ordered', False)

        for idx, item in enumerate(children, 1):
            if item.get('type') != 'list_item':
                continue
            para = self._new_para()
            para.add_run(f'{idx}. ' if is_ordered else '• ')
            for child in item.get('children', []):
                if child.get('type') == 'list':
                    self._process_list_legacy(doc, child, depth + 1)
                elif child.get('type') in ('paragraph', 'block_text'):
                    self._apply_inline_formatting(para, child.get('children', []))
                elif child.get('type') != 'blank_line':
                    self._apply_inline_formatting(para, [child])
            self._apply_bhk_style(para)
            if depth > 0:
                para.paragraph_format.left_indent = Inches(0.25 * depth)

    def _process_paragraph(self, doc: Document, node: Dict[str, Any]) -> None:
        children = node.get('children', [])
        if not self._extract_text(children).strip():
            return
        if self.v2:
            para = self._new_para(S_FIRST if self._after_heading else S_TEXT)
            self._after_heading = False
            self._apply_inline_formatting(para, children)
            return
        para = self._new_para()
        self._apply_inline_formatting(para, children)
        self._apply_bhk_style(para)

    def _process_quote(self, doc: Document, node: Dict[str, Any]) -> None:
        for child in node.get('children', []):
            if child.get('type') not in ('paragraph', 'block_text'):
                continue
            if not self._extract_text(child.get('children', [])).strip():
                continue
            if self.v2:
                para = self._new_para(S_QUOTE)
            else:
                para = self._new_para()
                self._apply_bhk_style(para)
            self._apply_inline_formatting(para, child.get('children', []))
        self._after_heading = False

    def _process_code_block(self, doc: Document, node: Dict[str, Any]) -> None:
        raw_code = node.get('raw', '').rstrip('\n')
        para = self._new_para(S_TEXT if self.v2 else None)
        para.add_run(raw_code)
        if self.v2:
            para.paragraph_format.alignment = 0  # left, no justification for code
        else:
            self._apply_bhk_style(para)
        for run in para.runs:
            run.font.name = 'Courier New'
        self._after_heading = False

    # ------------------------------------------------------------ inline
    def _apply_inline_formatting(self, para, children: List[Dict[str, Any]],
                                 bold: bool = False, italic: bool = False) -> None:
        """Apply inline formatting (bold, italic, text) to paragraph; nested emphasis is kept."""
        for child in children:
            child_type = child.get('type', '')

            if child_type == 'text':
                self._run(para, child.get('raw', ''), bold, italic)
            elif child_type == 'strong':
                self._apply_inline_formatting(para, child.get('children', []), True, italic)
            elif child_type == 'emphasis':
                self._apply_inline_formatting(para, child.get('children', []), bold, True)
            elif child_type == 'codespan':
                run = self._run(para, child.get('raw', ''), bold, italic)
                run.font.name = 'Courier New'
            elif child_type == 'link':
                link_text = self._extract_text(child.get('children', []))
                url = child.get('attrs', {}).get('url', '')
                label = link_text if not url or link_text == url else f'{link_text} ({url})'
                run = self._run(para, label, bold, italic)
                run.font.underline = True
            elif child_type == 'linebreak':
                para.add_run().add_break()
            elif child_type == 'softbreak':
                self._run(para, ' ', bold, italic)
            else:
                text = self._extract_text([child])
                if text:
                    self._run(para, text, bold, italic)

    @staticmethod
    def _run(para, text: str, bold: bool, italic: bool):
        run = para.add_run(text)
        if bold:
            run.bold = True
        if italic:
            run.italic = True
        return run

    def _extract_text(self, children: List[Dict[str, Any]]) -> str:
        """Extract plain text from AST nodes."""
        text_parts = []
        for child in children:
            if isinstance(child, str):
                text_parts.append(child)
            elif child.get('type') == 'text':
                text_parts.append(child.get('raw', ''))
            elif child.get('type') == 'softbreak':
                text_parts.append(' ')
            elif 'children' in child:
                text_parts.append(self._extract_text(child['children']))
            elif 'raw' in child:
                text_parts.append(child['raw'])
        return ''.join(text_parts)

    def _apply_bhk_style(self, para) -> None:
        """Legacy: apply BHK_Standard, fall back to Normal."""
        try:
            para.style = 'BHK_Standard'
        except KeyError:
            logger.warning("BHK_Standard style not found in template, using Normal")
            try:
                para.style = 'Normal'
            except KeyError:
                logger.warning("Normal style also not found, using default")

    # ------------------------------------------------------- fallback parser
    def _convert_simple(self, doc: Document, text: str) -> None:
        """Fallback without mistune: line-based headings, lists and paragraphs."""
        for line in text.split('\n'):
            if line.strip() in ['---', '***', '___'] or not line.strip():
                continue

            heading_match = re.match(r'^(#{1,7})\s+(.+)$', line)
            if heading_match:
                level = len(heading_match.group(1))
                heading_text = heading_match.group(2)
                if self.v2:
                    para = self._new_para("berschrift%d" % min(level, MAX_HEADING))
                    self._apply_simple_inline_formatting(para, strip_manual_number(heading_text))
                    self._after_heading = True
                    continue
                para = self._new_para()
                self._apply_simple_inline_formatting(para, heading_text)
                for run in para.runs:
                    run.bold = True
                self._apply_bhk_style(para)
                para.paragraph_format.space_after = Pt(6)
                continue

            list_match = re.match(r'^[\s]*[-*+]\s+(.+)$', line)
            numbered_match = re.match(r'^[\s]*(\d+)[.)]\s+(.+)$', line)
            if self.v2 and (list_match or numbered_match):
                para = self._new_para(S_BULLET[0] if list_match else S_NUMBER[0])
                self._apply_simple_inline_formatting(
                    para, list_match.group(1) if list_match else numbered_match.group(2))
                self._after_heading = False
                continue
            if list_match:
                para = self._new_para()
                para.add_run('• ')
                self._apply_simple_inline_formatting(para, list_match.group(1))
                self._apply_bhk_style(para)
                continue
            if numbered_match:
                para = self._new_para()
                para.add_run(f'{numbered_match.group(1)}. ')
                self._apply_simple_inline_formatting(para, numbered_match.group(2))
                self._apply_bhk_style(para)
                continue

            if self.v2:
                para = self._new_para(S_FIRST if self._after_heading else S_TEXT)
                self._after_heading = False
                self._apply_simple_inline_formatting(para, line)
            else:
                para = self._new_para()
                self._apply_simple_inline_formatting(para, line)
                self._apply_bhk_style(para)

    def _apply_simple_inline_formatting(self, para, text: str) -> None:
        """Simple regex inline formatting: **bold** and _italic_."""
        bold_pattern = r'\*\*(.+?)\*\*|__(.+?)__'
        italic_pattern = r'\*(.+?)\*|_(.+?)_'
        remaining = text
        while remaining:
            bold_match = re.search(bold_pattern, remaining)
            italic_match = re.search(italic_pattern, remaining)
            first_match = None
            match_type = None
            if bold_match and (not italic_match or bold_match.start() <= italic_match.start()):
                first_match, match_type = bold_match, 'bold'
            elif italic_match:
                first_match, match_type = italic_match, 'italic'
            if not first_match:
                para.add_run(remaining)
                break
            if first_match.start():
                para.add_run(remaining[:first_match.start()])
            run = para.add_run(first_match.group(1) or first_match.group(2))
            if match_type == 'bold':
                run.bold = True
            else:
                run.italic = True
            remaining = remaining[first_match.end():]
