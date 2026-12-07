# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile

ROLE_KEYWORDS: dict[str, list[str]] = {
    "sdet": ["playwright", "cypress", "selenium", "typescript", "python", "ci/cd", "api testing", "k6", "docker", "kubernetes"],
    "qa": ["test automation", "playwright", "selenium", "regression", "ci/cd", "api", "jira", "postman", "performance"],
    "backend": ["python", "go", "java", "postgresql", "kafka", "redis", "docker", "kubernetes", "rest", "microservices"],
    "frontend": ["typescript", "react", "next.js", "playwright", "css", "accessibility", "vite", "testing"],
    "devops": ["kubernetes", "aws", "terraform", "docker", "ci/cd", "github actions", "prometheus", "datadog"],
}

KNOWN_SKILLS = sorted({kw for kws in ROLE_KEYWORDS.values() for kw in kws} | {
    "aws", "eks", "sql", "graphql", "grpc", "jenkins", "github actions", "datadog", "sentry", "temporal", "opencv", "ffmpeg",
})


MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_DOCX_UNCOMPRESSED = 25 * 1024 * 1024
MAX_DOCX_ENTRIES = 250


def extract_text_from_upload(filename: str, data: bytes) -> tuple[str, dict]:
    """Extract plain text from .docx, .pdf, .txt, or .md uploads with zip-bomb/macro guards."""
    if len(data or b"") > MAX_UPLOAD_BYTES:
        return "", {"parseable": False, "format": "unknown", "error": "File exceeds 5 MB limit"}
    lower = (filename or "").lower()
    if lower.endswith(".docm"):
        return "", {"parseable": False, "format": "docm", "error": "Macro-enabled documents (.docm) are blocked"}
    if lower.endswith(".docx"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                infos = zf.infolist()
                if len(infos) > MAX_DOCX_ENTRIES:
                    return "", {"parseable": False, "format": "docx", "error": "DOCX archive has too many entries"}
                if sum(i.file_size for i in infos) > MAX_DOCX_UNCOMPRESSED:
                    return "", {"parseable": False, "format": "docx", "error": "DOCX uncompressed size exceeds safety limit (zip-bomb guard)"}
                if any("vbaproject.bin" in i.filename.lower() for i in infos):
                    return "", {"parseable": False, "format": "docx", "error": "DOCX contains macros (vbaProject.bin) and was rejected"}
                xml_bytes = zf.read("word/document.xml")
            if b"<!DOCTYPE" in xml_bytes or b"<!ENTITY" in xml_bytes:
                return "", {"parseable": False, "format": "docx", "error": "DOCX XML contains disallowed DTD/ENTITY"}
            root = ET.fromstring(xml_bytes)
            paras: list[str] = []
            for p in root.iter():
                if p.tag.endswith("}p"):
                    txt = "".join(t.text or "" for t in p.iter() if t.tag.endswith("}t"))
                    if txt.strip():
                        paras.append(txt.strip())
            text = "\n".join(paras)
            return text, {"parseable": bool(text.strip()), "format": "docx"}
        except Exception as e:
            return "", {"parseable": False, "format": "docx", "error": str(e)}

    if lower.endswith(".pdf"):
        try:
            import pypdf  # type: ignore

            reader = pypdf.PdfReader(io.BytesIO(data))
            text = "\n".join((pg.extract_text() or "") for pg in reader.pages).strip()
            return text, {"parseable": bool(text), "format": "pdf"}
        except Exception:
            pass
        if shutil.which("pdftotext"):
            try:
                proc = subprocess.run(["pdftotext", "-", "-"], input=data, capture_output=True, timeout=10)
                text = proc.stdout.decode("utf-8", errors="ignore").strip()
                if text:
                    return text, {"parseable": True, "format": "pdf"}
            except Exception:
                pass
        # Lightweight fallback: extract ASCII parenthesized strings in PDF text streams
        chunks = re.findall(rb"\(([^()]{3,200})\)", data)
        text = " ".join(c.decode("latin1", errors="ignore") for c in chunks).strip()
        return text, {"parseable": len(text) > 40, "format": "pdf"}

    text = data.decode("utf-8", errors="ignore").strip()
    return text, {"parseable": bool(text), "format": "text"}


def parse_resume_to_profile(text: str) -> dict:
    """Parse resume text into structured fields for user review and verification."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    lower = (text or "").lower()

    email_m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text or "")
    phone_m = re.search(r"(?:\+?\d[\d\s-]{8,14}\d)", text or "")
    linkedin_m = re.search(r"https?://(?:www\.)?linkedin\.com/in/[\w-]+", text or "", re.I)
    github_m = re.search(r"https?://(?:www\.)?github\.com/[\w-]+", text or "", re.I)

    skills = [sk for sk in KNOWN_SKILLS if re.search(rf"\b{re.escape(sk)}\b", lower)]

    title_pats = re.compile(r"\b(senior|staff|lead|principal)?\s*(sdet|qa engineer|software engineer|quality engineer|automation engineer|backend engineer|developer)\b", re.I)
    titles: list[str] = []
    companies: list[dict] = []
    education: list[str] = []
    certifications: list[str] = []

    date_re = re.compile(r"((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)?\s*\d{4}\s*[-–—to]+\s*(?:present|current|\w*\s*\d{4}))", re.I)
    for ln in lines:
        if title_pats.search(ln) and len(ln) < 100:
            titles.append(ln)
        dm = date_re.search(ln)
        if dm and len(ln) < 120:
            parts = re.split(r"\s*[@|·,—-]\s*", ln[: dm.start()].strip())
            companies.append({
                "company": parts[-1] if len(parts) > 1 else ln[: dm.start()].strip(),
                "role": parts[0] if parts else "",
                "dates": dm.group(1).strip(),
            })
        if re.search(r"\b(b\.?tech|b\.?e\.?|m\.?tech|bachelor|master|b\.?sc|m\.?sc|university|institute)\b", ln, re.I):
            education.append(ln)
        if re.search(r"\b(certified|certification|aws certified|istqb|ckad|cka)\b", ln, re.I):
            certifications.append(ln)

    unique_titles = list(dict.fromkeys(titles))[:6]
    unique_skills = sorted(set(skills))
    sk_set = set(unique_skills)

    suggested: list[str] = list(unique_titles)
    if sk_set & {"playwright", "selenium", "cypress", "pytest", "k6", "rest assured", "appium"}:
        suggested.extend(["Senior SDET", "Staff Quality Engineer", "Lead QA Automation Engineer", "Test Automation Architect", "Quality Engineering Manager"])
    elif sk_set & {"react", "typescript", "javascript"} and not (sk_set & {"kubernetes", "docker", "terraform"}):
        suggested.extend(["Senior Frontend Engineer", "Full-Stack Engineer", "UI Platform Engineer", "Staff Frontend Engineer", "Design Systems Engineer"])
    elif sk_set & {"python", "java", "go", "fastapi", "postgresql", "aws", "kubernetes", "docker"}:
        suggested.extend(["Senior Backend Engineer", "Staff Software Engineer", "Platform / Cloud Engineer", "Distributed Systems Engineer", "Tech Lead"])
    else:
        suggested.extend(["Software Engineer", "Senior Software Engineer", "Product Engineer", "QA Automation Engineer", "Technical Lead"])

    suggested_roles = list(dict.fromkeys(r.strip() for r in suggested if r.strip()))[:5]

    return {
        "contact": {
            "email": email_m.group(0) if email_m else "",
            "phone": phone_m.group(0).strip() if phone_m else "",
            "linkedin": linkedin_m.group(0) if linkedin_m else "",
            "github": github_m.group(0) if github_m else "",
        },
        "titles": unique_titles,
        "suggested_roles": suggested_roles,
        "companies": companies[:8],
        "skills": unique_skills,
        "education": list(dict.fromkeys(education))[:4],
        "certifications": list(dict.fromkeys(certifications))[:6],
    }


def check_resume_readiness(text: str, target_roles: list[str], parseable: bool = True) -> dict:
    """Check Resume Readiness (parseability, standard sections, contact info, role keyword coverage, formatting fixes)."""
    t = text or ""
    lower = t.lower()
    fixes: list[str] = []

    # 1. Parseability
    word_count = len(t.split())
    if not parseable or word_count < 40:
        parse_status = "fail"
        fixes.append("Upload a text-selectable PDF or DOCX (avoid scanned images or flattened Canva exports).")
    elif word_count < 150:
        parse_status = "warn"
        fixes.append("Resume text looks brief (<150 words); verify all experience bullets extracted cleanly.")
    else:
        parse_status = "pass"

    # 2. Standard sections
    sections = {
        "experience": bool(re.search(r"\b(experience|employment|work history)\b", lower)),
        "skills": bool(re.search(r"\b(skills|technologies|technical stack)\b", lower)),
        "education": bool(re.search(r"\b(education|academic|degree)\b", lower)),
        "summary": bool(re.search(r"\b(summary|profile|about)\b", lower)),
    }
    missing_sections = [k for k, ok in sections.items() if not ok]
    if missing_sections:
        fixes.append(f"Add standard section headings: {', '.join(missing_sections)}.")

    # 3. Contact info
    has_email = bool(re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", t))
    has_phone = bool(re.search(r"\+?\d[\d\s-]{8,14}\d", t))
    has_links = bool(re.search(r"(linkedin\.com|github\.com)", lower))
    if not has_email:
        fixes.append("Include a professional email address in the header.")
    if not has_phone:
        fixes.append("Include a reachable phone number.")
    if not has_links:
        fixes.append("Add LinkedIn or GitHub profile URLs.")

    # 4. Keyword coverage against chosen target roles
    role_coverage: dict[str, dict] = {}
    for role in target_roles or ["sdet"]:
        rk = next((k for k in ROLE_KEYWORDS if k in role.lower()), "sdet")
        kws = ROLE_KEYWORDS[rk]
        matched = [k for k in kws if re.search(rf"\b{re.escape(k)}\b", lower)]
        missing = [k for k in kws if k not in matched]
        role_coverage[role] = {"matched": matched, "missing": missing}
        if missing:
            fixes.append(f"For {role}, consider highlighting verified experience with: {', '.join(missing[:5])}.")

    # 5. Formatting issues
    formatting_issues: list[str] = []
    if "\t" in t or "|" in t and t.count("|") > 12:
        formatting_issues.append("Heavy pipe/tab characters detected — avoid multi-column tables that scramble reading order.")
    if not re.search(r"\b20\d{2}\b", t):
        formatting_issues.append("No employment years detected; include YYYY-YYYY dates on each role.")
    fixes.extend(formatting_issues)

    return {
        "parseability": {"status": parse_status, "word_count": word_count},
        "standard_sections": {"found": [k for k, ok in sections.items() if ok], "missing": missing_sections},
        "contact_info": {"email": has_email, "phone": has_phone, "links": has_links},
        "keyword_coverage": role_coverage,
        "formatting_issues": formatting_issues,
        "fixes": fixes,
    }
