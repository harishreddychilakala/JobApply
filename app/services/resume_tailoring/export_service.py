"""ATS-friendly single-column PDF (ReportLab) and DOCX (python-docx) exporters."""

from html import escape
from io import BytesIO

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer

from app.schemas.tailored_resume import TailoredResumeContent


def _safe_url(url: str | None) -> str | None:
    if not url:
        return None
    cleaned = url.strip()
    if cleaned.lower().startswith(("http://", "https://")):
        return cleaned
    return None


def export_resume_pdf(content: TailoredResumeContent) -> bytes:
    """Render an ATS-friendly single-column PDF with standard fonts and clickable links."""
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=LETTER,
        leftMargin=0.6 * inch,
        rightMargin=0.6 * inch,
        topMargin=0.55 * inch,
        bottomMargin=0.55 * inch,
        title=f"{content.header.full_name} - Resume",
    )

    name_style = ParagraphStyle(
        "Name", fontName="Helvetica-Bold", fontSize=18, leading=22, textColor=HexColor("#0f172a"), spaceAfter=4
    )
    contact_style = ParagraphStyle(
        "Contact", fontName="Helvetica", fontSize=9.5, leading=13, textColor=HexColor("#334155"), spaceAfter=10
    )
    heading_style = ParagraphStyle(
        "Heading",
        fontName="Helvetica-Bold",
        fontSize=10.5,
        leading=13,
        textColor=HexColor("#0f172a"),
        spaceBefore=10,
        spaceAfter=3,
    )
    body_style = ParagraphStyle(
        "Body", fontName="Helvetica", fontSize=9.5, leading=13.5, textColor=HexColor("#1e293b"), spaceAfter=4
    )
    subheading_style = ParagraphStyle(
        "Subheading",
        fontName="Helvetica-Bold",
        fontSize=9.8,
        leading=13,
        textColor=HexColor("#0f172a"),
        spaceBefore=5,
        spaceAfter=1,
    )
    bullet_style = ParagraphStyle(
        "Bullet",
        fontName="Helvetica",
        fontSize=9.3,
        leading=13,
        leftIndent=14,
        textColor=HexColor("#1e293b"),
        spaceAfter=2,
    )

    story: list = []
    story.append(Paragraph(escape(content.header.full_name), name_style))

    contact_parts: list[str] = []
    for val in (content.header.location, content.header.phone_number, content.header.email):
        if val:
            contact_parts.append(escape(val))
    for label, raw_url in (
        ("LinkedIn", content.header.linkedin_url),
        ("GitHub", content.header.github_url),
        ("Portfolio", content.header.portfolio_url),
    ):
        url = _safe_url(raw_url)
        if url:
            contact_parts.append(f'<link href="{escape(url)}" color="#1d4ed8">{label}</link>')
    if contact_parts:
        story.append(Paragraph(" | ".join(contact_parts), contact_style))

    def _add_section_header(title: str) -> None:
        story.append(Paragraph(escape(title.upper()), heading_style))
        story.append(HRFlowable(width="100%", thickness=0.75, color=HexColor("#cbd5e1"), spaceAfter=5))

    if content.professional_summary:
        _add_section_header("Summary")
        story.append(Paragraph(escape(content.professional_summary), body_style))

    if content.skills:
        _add_section_header("Skills")
        for sec in content.skills:
            if sec.skills:
                story.append(
                    Paragraph(
                        f"<b>{escape(sec.category)}:</b> {escape(', '.join(sec.skills))}",
                        body_style,
                    )
                )

    if content.experience:
        _add_section_header("Experience")
        for exp in content.experience:
            meta = " | ".join(p for p in (exp.employment_type, exp.duration) if p)
            line = f"{escape(exp.role)} — {escape(exp.company)}"
            if meta:
                line += f" ({escape(meta)})"
            story.append(Paragraph(line, subheading_style))
            for bullet in exp.bullets:
                story.append(Paragraph(f"• {escape(bullet)}", bullet_style))

    if content.projects:
        _add_section_header("Projects")
        for proj in content.projects:
            title_line = escape(proj.project_name)
            if proj.technologies_used:
                title_line += f" | <font color='#475569'>{escape(', '.join(proj.technologies_used))}</font>"
            story.append(Paragraph(title_line, subheading_style))
            if proj.description:
                story.append(Paragraph(escape(proj.description), body_style))
            for bullet in proj.bullets:
                story.append(Paragraph(f"• {escape(bullet)}", bullet_style))

    if content.education:
        _add_section_header("Education")
        for edu in content.education:
            degree_line = " — ".join(p for p in (edu.degree, edu.specialization) if p)
            years = " - ".join(str(y) for y in (edu.start_year, edu.graduation_year) if y)
            meta = " | ".join(p for p in (years, edu.cgpa_or_percentage) if p)
            story.append(Paragraph(f"{escape(edu.institution)}", subheading_style))
            detail = " • ".join(p for p in (degree_line, meta) if p)
            if detail:
                story.append(Paragraph(escape(detail), body_style))

    if content.certifications:
        _add_section_header("Certifications")
        for cert in content.certifications:
            parts = [escape(cert.certification_name)]
            if cert.issuing_organization:
                parts.append(escape(cert.issuing_organization))
            if cert.issue_date:
                parts.append(escape(cert.issue_date))
            line = " — ".join(parts)
            url = _safe_url(cert.credential_url)
            if url:
                line += f' (<link href="{escape(url)}" color="#1d4ed8">Verify</link>)'
            story.append(Paragraph(f"• {line}", bullet_style))

    if content.languages:
        _add_section_header("Languages")
        lang_text = ", ".join(
            f"{l.language} ({l.proficiency})" if l.proficiency else l.language
            for l in content.languages
        )
        story.append(Paragraph(escape(lang_text), body_style))

    if content.achievements:
        _add_section_header("Achievements")
        for item in content.achievements:
            story.append(Paragraph(f"• {escape(item)}", bullet_style))

    story.append(Spacer(1, 0.05 * inch))
    doc.build(story)
    return buffer.getvalue()


def _add_docx_hyperlink(paragraph, text: str, url: str) -> None:
    part = paragraph.part
    r_id = part.relate_to(url, RT.HYPERLINK, is_external=True)

    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), r_id)

    new_run = OxmlElement("w:r")
    r_pr = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "1D4ED8")
    r_pr.append(color)
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    r_pr.append(underline)
    new_run.append(r_pr)

    t_el = OxmlElement("w:t")
    t_el.text = text
    new_run.append(t_el)
    hyperlink.append(new_run)
    paragraph._p.append(hyperlink)


def export_resume_docx(content: TailoredResumeContent) -> bytes:
    """Render an ATS-friendly single-column DOCX document without layout tables."""
    doc = Document()
    for section in doc.sections:
        section.top_margin = Inches(0.55)
        section.bottom_margin = Inches(0.55)
        section.left_margin = Inches(0.6)
        section.right_margin = Inches(0.6)

    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10)

    name_p = doc.add_paragraph()
    name_p.paragraph_format.space_after = Pt(2)
    name_run = name_p.add_run(content.header.full_name)
    name_run.bold = True
    name_run.font.size = Pt(18)
    name_run.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)

    contact_p = doc.add_paragraph()
    contact_p.paragraph_format.space_after = Pt(8)
    plain_items = [v for v in (content.header.location, content.header.phone_number, content.header.email) if v]
    for idx, val in enumerate(plain_items):
        if idx > 0:
            contact_p.add_run(" | ")
        contact_p.add_run(val)
    links = [
        (label, _safe_url(raw))
        for label, raw in (
            ("LinkedIn", content.header.linkedin_url),
            ("GitHub", content.header.github_url),
            ("Portfolio", content.header.portfolio_url),
        )
    ]
    links = [(label, u) for label, u in links if u]
    has_prior = bool(plain_items)
    for label, url in links:
        if has_prior:
            contact_p.add_run(" | ")
        _add_docx_hyperlink(contact_p, label, url or "")
        has_prior = True

    def _section_heading(title: str) -> None:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(10)
        p.paragraph_format.space_after = Pt(3)
        r = p.add_run(title.upper())
        r.bold = True
        r.font.size = Pt(10.5)
        r.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)
        p_bdr = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        bottom.set(qn("w:val"), "single")
        bottom.set(qn("w:sz"), "6")
        bottom.set(qn("w:color"), "CBD5E1")
        p_bdr.append(bottom)
        p._p.get_or_add_pPr().append(p_bdr)

    if content.professional_summary:
        _section_heading("Summary")
        doc.add_paragraph(content.professional_summary)

    if content.skills:
        _section_heading("Skills")
        for sec in content.skills:
            if sec.skills:
                p = doc.add_paragraph()
                p.paragraph_format.space_after = Pt(2)
                lead = p.add_run(f"{sec.category}: ")
                lead.bold = True
                p.add_run(", ".join(sec.skills))

    if content.experience:
        _section_heading("Experience")
        for exp in content.experience:
            meta = " | ".join(p for p in (exp.employment_type, exp.duration) if p)
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(1)
            r = p.add_run(f"{exp.role} — {exp.company}" + (f" ({meta})" if meta else ""))
            r.bold = True
            for bullet in exp.bullets:
                bp = doc.add_paragraph(bullet, style="List Bullet")
                bp.paragraph_format.space_after = Pt(1.5)

    if content.projects:
        _section_heading("Projects")
        for proj in content.projects:
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(1)
            r = p.add_run(proj.project_name)
            r.bold = True
            if proj.technologies_used:
                p.add_run(f" | {', '.join(proj.technologies_used)}")
            if proj.description:
                dp = doc.add_paragraph(proj.description)
                dp.paragraph_format.space_after = Pt(2)
            for bullet in proj.bullets:
                bp = doc.add_paragraph(bullet, style="List Bullet")
                bp.paragraph_format.space_after = Pt(1.5)

    if content.education:
        _section_heading("Education")
        for edu in content.education:
            p = doc.add_paragraph()
            p.paragraph_format.space_after = Pt(1)
            r = p.add_run(edu.institution)
            r.bold = True
            degree_line = " — ".join(p_item for p_item in (edu.degree, edu.specialization) if p_item)
            years = " - ".join(str(y) for y in (edu.start_year, edu.graduation_year) if y)
            meta = " | ".join(p_item for p_item in (years, edu.cgpa_or_percentage) if p_item)
            detail = " • ".join(p_item for p_item in (degree_line, meta) if p_item)
            if detail:
                doc.add_paragraph(detail)

    if content.certifications:
        _section_heading("Certifications")
        for cert in content.certifications:
            text_parts = [cert.certification_name]
            if cert.issuing_organization:
                text_parts.append(cert.issuing_organization)
            if cert.issue_date:
                text_parts.append(cert.issue_date)
            bp = doc.add_paragraph(" — ".join(text_parts), style="List Bullet")
            url = _safe_url(cert.credential_url)
            if url:
                bp.add_run(" (")
                _add_docx_hyperlink(bp, "Verify", url)
                bp.add_run(")")

    if content.languages:
        _section_heading("Languages")
        doc.add_paragraph(
            ", ".join(
                f"{l.language} ({l.proficiency})" if l.proficiency else l.language
                for l in content.languages
            )
        )

    if content.achievements:
        _section_heading("Achievements")
        for item in content.achievements:
            doc.add_paragraph(item, style="List Bullet")

    buffer = BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
