#!/usr/bin/env python3
"""
Reference slide builder — executed in Dify sandbox.
Agent 3 uses this as canonical template; LLM may extend but must preserve brand rules.
"""

import os
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_AUTO_SIZE
from pptx.util import Inches, Pt

FACTORY_DATA = Path(os.environ.get("FACTORY_DATA", "/factory-data"))
OUTPUT_DIR = FACTORY_DATA / "outputs" / "slides"
PNG_DIR = FACTORY_DATA / "outputs" / "png"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
PNG_DIR.mkdir(parents=True, exist_ok=True)

BRAND = {
    "primary": RGBColor(0x00, 0x33, 0x66),
    "secondary": RGBColor(0x00, 0x66, 0xCC),
    "accent": RGBColor(0x00, 0xA6, 0x51),
    "background": RGBColor(0xF5, 0xF7, 0xFA),
    "text": RGBColor(0x1A, 0x1A, 0x2E),
}

SLIDES = [
    ("Kapak", "Dijital Bankacılık İnovasyon Platformu", "Hackathon Factory 2026"),
    ("Executive Summary", "Pazar fırsatı 2.4B TL TAM", "3 ürünlü stratejik çerçeve"),
    ("Problem Tanımı", "KOBİ'lerin %67'si kredi onay sürecinden memnun değil", "Ortalama bekleme: 14 gün"),
    ("Pazar Büyüklüğü", "TAM: 2.4B TL | SAM: 890M TL | SOM: 120M TL", "Yıllık %23 büyüme"),
    ("Ürün 1: Hızlı Kredi Hattı", "AI destekli 24 saat onay", "Hedef: KOBİ esnaf segmenti"),
    ("Ürün 2: Dijital Cüzdan", "Embedded finance API", "Hedef: Z kuşağı"),
    ("Ürün 3: Emekli Dostu Bankacılık", "Basitleştirilmiş UX + şube entegrasyonu", "Hedef: 60+ yaş"),
    ("Persona Bulguları", "3 persona × 3 ürün değerlendirme matrisi", "Ortalama desirability: 7.2/10"),
    ("İş Modeli", "SaaS + transaction fee + interchange", "3 yıl EBITDA pozitif"),
    ("Teknoloji Mimarisi", "Microservices + Open Banking API", "AWS Istanbul region"),
    ("Düzenleyici Uyum", "BDDK lisans: elektronik para kuruluşu", "KVKK + MASAK uyumlu"),
    ("Go-to-Market", "Faz 1: İstanbul + Bursa pilot", "Faz 2: 10 il genişleme"),
    ("Finansal Projeksiyon", "Y1: 12M | Y2: 45M | Y3: 98M TL gelir", "CAC payback: 8 ay"),
    ("Risk Matrisi", "Düzenleyici: Orta | Teknik: Düşük | Pazar: Orta", "Mitigasyon planları aktif"),
    ("Yol Haritası", "Q1 MVP → Q2 Pilot → Q3 Scale → Q4 Series A", "12 aylık milestone"),
    ("Teşekkür", "Sorularınız?", "info@hackathonfactory.com"),
]


def rgb_to_hex(color: RGBColor) -> str:
    return f"#{color[0]:02x}{color[1]:02x}{color[2]:02x}"


def add_branded_slide(prs: Presentation, title: str, line1: str, line2: str) -> None:
    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)
    background = slide.background
    fill = background.fill
    fill.solid()
    fill.fore_color.rgb = BRAND["background"]

    header = slide.shapes.add_shape(1, Inches(0), Inches(0), Inches(10), Inches(1.2))
    header.fill.solid()
    header.fill.fore_color.rgb = BRAND["primary"]
    header.line.fill.background()

    title_box = slide.shapes.add_textbox(Inches(0.5), Inches(0.15), Inches(9), Inches(0.9))
    tf = title_box.text_frame
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    p = tf.paragraphs[0]
    p.text = title
    p.font.size = Pt(28)
    p.font.bold = True
    p.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
    p.alignment = PP_ALIGN.LEFT

    body = slide.shapes.add_textbox(Inches(0.7), Inches(2.0), Inches(8.6), Inches(4.5))
    btf = body.text_frame
    btf.word_wrap = True
    for i, text in enumerate([line1, line2]):
        para = btf.paragraphs[0] if i == 0 else btf.add_paragraph()
        para.text = text
        para.font.size = Pt(18 if i == 0 else 14)
        para.font.color.rgb = BRAND["text"]
        para.space_after = Pt(12)

    accent_line = slide.shapes.add_shape(1, Inches(0.5), Inches(1.5), Inches(2), Inches(0.08))
    accent_line.fill.solid()
    accent_line.fill.fore_color.rgb = BRAND["accent"]
    accent_line.line.fill.background()


def build_presentation() -> Path:
    prs = Presentation()
    prs.slide_width = Inches(10)
    prs.slide_height = Inches(5.625)

    for title, l1, l2 in SLIDES:
        add_branded_slide(prs, title, l1, l2)

    pptx_path = OUTPUT_DIR / "hackathon_presentation.pptx"
    prs.save(str(pptx_path))
    return pptx_path


def export_pngs(pptx_path: Path) -> list[str]:
    from pdf2image import convert_from_path
    import subprocess
    import tempfile

    pdf_path = pptx_path.with_suffix(".pdf")
    subprocess.run(
        ["libreoffice", "--headless", "--convert-to", "pdf", "--outdir", str(pptx_path.parent), str(pptx_path)],
        check=True,
        capture_output=True,
    )

    png_paths: list[str] = []
    pages = convert_from_path(str(pdf_path), dpi=150, size=(1920, 1080))
    for i, page in enumerate(pages, start=1):
        out = PNG_DIR / f"slide_{i:02d}.png"
        page.save(str(out), "PNG")
        png_paths.append(str(out))
    return png_paths


if __name__ == "__main__":
    pptx = build_presentation()
    pngs = export_pngs(pptx)
    print(f"PPTX: {pptx}")
    print(f"PNG count: {len(pngs)}")
    for p in pngs:
        print(p)
